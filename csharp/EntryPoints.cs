using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using System.Xml;
using System.Xml.Linq;

record ViewFile(string Path, XElement Root, INamedTypeSymbol Owner) {
    public static IEnumerable<ViewFile> Read(string root, CSharpCompilation compilation) {
        var options=new EnumerationOptions {RecurseSubdirectories=true,AttributesToSkip=FileAttributes.ReparsePoint|FileAttributes.Hidden};
        foreach(var file in Directory.EnumerateFiles(root,"*.xaml",options)){
            var path=System.IO.Path.GetRelativePath(root,file).Replace('\\','/');
            if(path.Split('/').Any(p=>p is "bin" or "obj" or "packages" or "node_modules" or "build")) continue;
            XElement element;
            try {
                using var reader=XmlReader.Create(file,new XmlReaderSettings {
                    DtdProcessing=DtdProcessing.Prohibit,XmlResolver=null,MaxCharactersInDocument=4000000
                });
                element=XElement.Load(reader,LoadOptions.SetLineInfo);
            }catch(XmlException){continue;}catch(IOException){continue;}
            var name=element.Attributes().FirstOrDefault(a=>a.Name.LocalName=="Class")?.Value;
            if(name!=null && compilation.GetTypeByMetadataName(name) is { } owner && owner.Locations.Any(l=>l.IsInSource))
                yield return new(path,element,owner);
        }
    }
    public static int Line(XObject obj)=>((IXmlLineInfo)obj).LineNumber;
    public bool Startup=>Root.Name.LocalName=="Application" && Root.Attribute("StartupUri")!=null;
    static string Caption(XElement element,string fallback) =>
        new[]{"Content","Text","Title","Name"}.Select(n=>element.Attributes().FirstOrDefault(a=>a.Name.LocalName==n)?.Value)
            .FirstOrDefault(s=>s is {Length:>0 and <=64} && !s.StartsWith('{'))??fallback;

    static INamedTypeSymbol? ViewType(XElement element,string text,Compilation compilation){
        var parts=text.Split(':');
        if(parts.Length!=2) return null;
        var ns=element.GetNamespaceOfPrefix(parts[0])?.NamespaceName;
        if(ns==null || !(ns.StartsWith("clr-namespace:") || ns.StartsWith("using:"))) return null;
        return compilation.GetTypeByMetadataName(ns.Split(':')[1].Split(';')[0]+"."+parts[1]);
    }
    public IEnumerable<(XAttribute Site,INamedTypeSymbol Type)> Templates(Compilation compilation){
        foreach(var attr in Root.DescendantsAndSelf().Attributes("ContentTemplate")){
            if(attr.Value.StartsWith("{DataTemplate ") && attr.Value.EndsWith('}') &&
               ViewType(attr.Parent!,attr.Value[14..^1].Trim(),compilation) is {} type) yield return (attr,type);
        }
    }
    public IEnumerable<(XAttribute Binding,string Caption,SyntaxNode Handler)> Commands(Compilation compilation){
        foreach(var attr in Root.DescendantsAndSelf().Attributes().Where(a=>a.Name.LocalName.EndsWith("Command"))){
            if(!attr.Value.StartsWith("{Binding ") || !attr.Value.EndsWith('}')) continue;
            var parts=attr.Value[9..^1].Split(',',StringSplitOptions.TrimEntries);
            if(parts.Skip(1).Any(p=>!p.StartsWith("Mode=") && !p.StartsWith("UpdateSourceTrigger="))) continue;
            var name=parts[0];
            if(name.StartsWith("Path=")) name=name[5..].Trim();
            if(!SyntaxFacts.IsValidIdentifier(name)) continue;
            var hint=attr.Parent!.AncestorsAndSelf().SelectMany(e=>e.Attributes()).FirstOrDefault(a=>a.Name.LocalName=="DataType");
            var context=hint==null?null:ViewType(hint.Parent!,hint.Value,compilation);
            if(hint==null){
                var assignments=Owner.DeclaringSyntaxReferences.SelectMany(r=>r.GetSyntax().DescendantNodes()
                    .OfType<AssignmentExpressionSyntax>()).Where(a=>a.Left.ToString() is "DataContext" or "BindingContext" or "this.DataContext" or "this.BindingContext").ToList();
                if(assignments.Count!=1) continue;
                var value=assignments[0].Right;
                context=compilation.GetSemanticModel(value.SyntaxTree).GetTypeInfo(value).Type as INamedTypeSymbol;
            }
            if(context==null) continue;
            var candidates=new HashSet<SyntaxNode>();
            foreach(var reference in context.DeclaringSyntaxReferences){
                var type=reference.GetSyntax();
                var model=compilation.GetSemanticModel(type.SyntaxTree);
                // CommunityToolkit generates a command property for annotated methods.
                foreach(var method in type.ChildNodes().OfType<MethodDeclarationSyntax>()){
                    if(!method.AttributeLists.SelectMany(l=>l.Attributes).Any(a=>
                        a.Name.ToString().Split('.').Last() is "RelayCommand" or "RelayCommandAttribute")) continue;
                    var stem=method.Identifier.ValueText;
                    if(stem.StartsWith("On") && stem.Length>2 && !char.IsLower(stem[2])) stem=stem[2..];
                    if(stem.EndsWith("Async") && method.ReturnType.ToString().Contains("Task")) stem=stem[..^5];
                    if(stem+"Command"==name) candidates.Add(method);
                }
                foreach(var creation in type.DescendantNodes().OfType<BaseObjectCreationExpressionSyntax>()){
                    var member=creation.Parent switch {
                        AssignmentExpressionSyntax a=>a.Left.ToString(),
                        EqualsValueClauseSyntax {Parent:PropertyDeclarationSyntax p}=>p.Identifier.ValueText,
                        ArrowExpressionClauseSyntax {Parent:PropertyDeclarationSyntax p}=>p.Identifier.ValueText,
                        _=>null
                    };
                    if(member!=name && member!="this."+name) continue;
                    var callback=creation.ArgumentList?.Arguments.FirstOrDefault()?.Expression;
                    if(callback is AnonymousFunctionExpressionSyntax lambda) candidates.Add(lambda.Body);
                    else if(callback!=null && Handlers.Method(model,callback) is IMethodSymbol method &&
                        method.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is MethodDeclarationSyntax handler) candidates.Add(handler);
                }
            }
            if(candidates.Count!=1) continue;
            var caption=Caption(attr.Parent!,name);
            var parameter=attr.Parent!.Attribute("CommandParameter")?.Value;
            if(parameter is {Length:>0 and <=32} && SyntaxFacts.IsValidIdentifier(parameter)) caption+=" · "+parameter;
            yield return (attr,caption,candidates.Single());
        }
    }
    public IEnumerable<(XAttribute Binding,string Caption,MethodDeclarationSyntax Handler)> Events(){
        foreach(var element in Root.DescendantsAndSelf()){
            foreach(var attr in element.Attributes()){
                if(attr.IsNamespaceDeclaration || !SyntaxFacts.IsValidIdentifier(attr.Value) ||
                   attr.Name.LocalName is "Name" or "Content" or "Text" or "Title" or "Class") continue;
                var handlers=Owner.GetMembers(attr.Value).OfType<IMethodSymbol>()
                    .Where(m=>!m.IsStatic && m.ReturnsVoid && m.Parameters.Length==2).ToArray();
                if(handlers.Length!=1 || handlers[0].DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is not MethodDeclarationSyntax handler) continue;
                yield return (attr,Caption(element,attr.Value),handler);
            }
        }
    }
}

static class Routes {
    static readonly string[] verbs=["Get","Post","Put","Delete","Patch","Head","Options"];
    static string? Literal(ExpressionSyntax? e,SemanticModel model) =>
        e!=null && model.GetConstantValue(e) is { HasValue:true,Value:string s } ? s:null;
    static string Name(AttributeSyntax a){
        var name=a.Name.ToString().Split('.').Last();
        return name.EndsWith("Attribute")?name[..^9]:name;
    }
    static string? Template(AttributeSyntax a,SemanticModel model)=>Literal(a.ArgumentList?.Arguments
        .FirstOrDefault(p=>p.NameEquals==null)?.Expression,model);
    static string Join(string prefix,string route)=>"/"+string.Join("/",new[]{prefix.Trim('/'),route.Trim('/')}.Where(s=>s.Length>0));
    public static IEnumerable<string> Controller(MethodDeclarationSyntax handler, SemanticModel model){
        if(handler.Parent is not ClassDeclarationSyntax type || !handler.Modifiers.Any(SyntaxKind.PublicKeyword)) yield break;
        var attrs=type.AttributeLists.SelectMany(l=>l.Attributes).ToArray();
        var methods=handler.AttributeLists.SelectMany(l=>l.Attributes).ToArray();
        if(methods.Any(a=>Name(a)=="NonAction")) yield break;
        var controller=type.Identifier.ValueText;
        if(controller.EndsWith("Controller")) controller=controller[..^10];
        else if(!attrs.Any(a=>Name(a) is "Controller" or "ApiController") &&
            type.BaseList?.Types.Any(t=>t.Type.ToString().Split('.').Last() is "ControllerBase" or "Controller")!=true) yield break;
        var prefixes=attrs.Where(a=>Name(a)=="Route").Select(a=>Template(a,model)??"").DefaultIfEmpty("");
        var routes=methods.Where(a=>Name(a)=="Route").Select(a=>Template(a,model)??"").DefaultIfEmpty("");
        var http=methods.Where(a=>verbs.Any(v=>Name(a)=="Http"+v)).ToArray();
        if(http.Length==0 && !methods.Any(a=>Name(a)=="Route")) yield break;
        foreach(var prefix in prefixes)
        foreach(var verb in http.DefaultIfEmpty())
        foreach(var suffix in routes){
            var template=verb==null?suffix:Template(verb,model)??suffix;
            var method=verb==null?"HTTP":Name(verb)[4..].ToUpperInvariant();
            var route=Join(template.StartsWith('/')||template.StartsWith("~/")?"":prefix,template.TrimStart('~'));
            if(route=="/" && prefix=="" && template=="") yield return method+" "+type.Identifier.ValueText+"."+handler.Identifier.ValueText;
            else yield return method+" "+route.Replace("[controller]",controller,StringComparison.OrdinalIgnoreCase)
                .Replace("[action]",handler.Identifier.ValueText,StringComparison.OrdinalIgnoreCase);
        }
    }
    public static (string Label,SyntaxNode Body)? Endpoint(InvocationExpressionSyntax call, SemanticModel model){
        if(call.Expression is not MemberAccessExpressionSyntax member || call.ArgumentList.Arguments.Count<2) return null;
        var verb=verbs.FirstOrDefault(v=>"Map"+v==member.Name.Identifier.ValueText);
        if(verb==null) return null;
        var arguments=call.ArgumentList.Arguments;
        var route=Literal(arguments[0].Expression,model);
        if(route==null) return null;
        var expression=arguments.Last().Expression;
        var handler=Handlers.Method(model,expression);
        var body=expression is AnonymousFunctionExpressionSyntax lambda?lambda.Body:
            handler?.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax();
        if(body==null) return null;
        var receiver=member.Expression;
        var versions=new List<string>();
        var visited=new HashSet<SyntaxNode>();
        while(visited.Add(receiver)){
            if(receiver is IdentifierNameSyntax id && model.GetSymbolInfo(id).Symbol?.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax()
                is VariableDeclaratorSyntax {Initializer.Value: {} init}) receiver=init;
            if(receiver is not InvocationExpressionSyntax group || group.Expression is not MemberAccessExpressionSyntax parent ||
               group.SyntaxTree!=model.SyntaxTree) break;
            var args=group.ArgumentList.Arguments;
            if(parent.Name.Identifier.ValueText=="MapGroup"){
                var prefix=Literal(args.FirstOrDefault()?.Expression,model);
                if(prefix==null) return null;
                route=Join(prefix,route);
            }else if(parent.Name.Identifier.ValueText=="HasApiVersion" && args.Count>0 &&
                args.All(a=>a.Expression.IsKind(SyntaxKind.NumericLiteralExpression))){
                versions.Insert(0,"v"+string.Join(".",args.Select(a=>a.Expression.ToString())));
            }
            receiver=parent.Expression;
        }
        var suffix=versions.Count>0?" · "+string.Join(", ",versions):"";
        return (verb.ToUpperInvariant()+" "+Join("",route)+suffix,body);
    }
}

static class Handlers {
    public static IMethodSymbol? Method(SemanticModel model,ExpressionSyntax value){
        var info=model.GetSymbolInfo(value);
        return info.Symbol as IMethodSymbol ?? (info.CandidateSymbols.Length==1?info.CandidateSymbols[0] as IMethodSymbol:null);
    }

    // Follow a command registration back through constructor delegate arguments.
    public static IEnumerable<(string Name,SyntaxNode Body)> ConsoleActions(
        InvocationExpressionSyntax call,SemanticModel model,IEnumerable<BaseObjectCreationExpressionSyntax> sites) {
        if(call.Expression is not MemberAccessExpressionSyntax member ||
           member.Name.Identifier.ValueText is not ("SetAction" or "SetHandler") ||
           call.ArgumentList.Arguments.FirstOrDefault()?.Expression is not {} callback ||
           !call.SyntaxTree.GetCompilationUnitRoot().Usings.Any(u=>u.Name?.ToString()=="System.CommandLine")) yield break;
        var label=member.Expression.ToString();
        if(callback is not AnonymousFunctionExpressionSyntax &&
            Method(model,callback)?.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is MethodDeclarationSyntax method){
            yield return (label,method);
            yield break;
        }
        var forwarded=callback is AnonymousFunctionExpressionSyntax {Body:InvocationExpressionSyntax invoke}
            ?invoke.Expression:callback;
        if(model.GetSymbolInfo(forwarded).Symbol is not IParameterSymbol parameter ||
           parameter.ContainingSymbol is not IMethodSymbol {MethodKind:MethodKind.Constructor} ctor){
            if(callback is AnonymousFunctionExpressionSyntax lambda) yield return (label,lambda.Body);
            yield break;
        }
        foreach(var site in sites){
            var caller=model.Compilation.GetSemanticModel(site.SyntaxTree);
            var info=caller.GetSymbolInfo(site);
            var target=info.Symbol??(info.CandidateSymbols.Length==1?info.CandidateSymbols[0]:null);
            if(!SymbolEqualityComparer.Default.Equals(ctor,target) || site.ArgumentList==null) continue;
            var args=site.ArgumentList.Arguments;
            var arg=args.FirstOrDefault(a=>a.NameColon?.Name.Identifier.ValueText==parameter.Name)
                ??args.ElementAtOrDefault(parameter.Ordinal);
            if(arg?.Expression is AnonymousFunctionExpressionSyntax action) yield return (label,action.Body);
            else if(arg!=null && Method(caller,arg.Expression)?.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is MethodDeclarationSyntax handler)
                yield return (label,handler);
        }
    }
}
