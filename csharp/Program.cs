using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Operations;

// Only parse saved text. Never evaluate a user's MSBuild files, analyzers or generators.
var root = args.Single();
var paths = JsonSerializer.Deserialize<string[]>(Console.In.ReadToEnd())!;
var trees = paths.Select(p => CSharpSyntaxTree.ParseText(File.ReadAllText(Path.Combine(root,p)), path:p)).ToArray();
var references = ((string)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES")!).Split(Path.PathSeparator)
    .Where(p => Path.GetFileName(p).StartsWith("System.")).Select(p => MetadataReference.CreateFromFile(p));
var implicitImports = CSharpSyntaxTree.ParseText("global using System; global using System.Collections.Generic; global using System.Threading; global using System.Threading.Tasks;");
var compilation = CSharpCompilation.Create("CodeFlowAnalysis", trees.Append(implicitImports), references);
var models = trees.ToDictionary(t => t, t => compilation.GetSemanticModel(t));
var nodes = new List<object>();
var edges = new List<Edge>();
var registrations = new Dictionary<ITypeSymbol,HashSet<ITypeSymbol>>(SymbolEqualityComparer.Default);
var localTypes = new Dictionary<ISymbol,HashSet<ITypeSymbol>>(SymbolEqualityComparer.Default);
var construction = new List<(BaseObjectCreationExpressionSyntax Site, IObjectCreationOperation Op)>();
var roots = new HashSet<string>();
var invocations = new List<InvocationExpressionSyntax>();
var seen = new HashSet<(string,string,string)>();

string? FileOf(ISymbol? symbol) => symbol?.OriginalDefinition.Locations
    .FirstOrDefault(l=>l.IsInSource)?.SourceTree?.FilePath;
int Line(SyntaxNode syntax) => syntax.GetLocation().GetLineSpan().StartLinePosition.Line+1;
string Display(ITypeSymbol type) => type.ToDisplayString(SymbolDisplayFormat.MinimallyQualifiedFormat);
string Arguments(ArgumentListSyntax? list) {
    if(list == null) return "()";
    var text = string.Join(", ", list.Arguments.Select(a =>
        a.DescendantNodes().Any(n=>n is LiteralExpressionSyntax or InterpolatedStringExpressionSyntax or LambdaExpressionSyntax)
          ? "…" : a.ToString().ReplaceLineEndings(" ")));
    return text.Length>64 ? "(…)" : "("+text+")";
}
Edge? Link(SyntaxNode site, ISymbol? target, string type, string label, bool unique=false) {
    var from=site.SyntaxTree.FilePath;
    var to=FileOf(target);
    if(string.IsNullOrEmpty(to) || to==from) return null;
    if(unique && !seen.Add((from,to,type))) return null;
    var edge=new Edge(from,to,type,label,Line(site));
    edges.Add(edge);
    return edge;
}
void Bind<T>(Dictionary<T,HashSet<ITypeSymbol>> map, T key, ITypeSymbol? impl) where T:notnull {
    if(impl==null || impl.TypeKind==TypeKind.Error) return;
    if(!map.TryGetValue(key,out var options)) map[key]=options=new(SymbolEqualityComparer.Default);
    options.Add(impl);
}
ITypeSymbol? Concrete(ITypeSymbol? contract, ISymbol? member=null) {
    if(contract==null) return null;
    if(member!=null && localTypes.TryGetValue(member,out var specific))
        return specific.Count==1 ? specific.Single() : null;
    if(registrations.TryGetValue(contract,out var options))
        return options.Count==1 ? options.Single() : null;
    return contract.TypeKind==TypeKind.Class && !contract.IsAbstract ? contract : null;
}

var creationSites=trees.SelectMany(t=>t.GetRoot().DescendantNodes().OfType<BaseObjectCreationExpressionSyntax>()).ToArray();
var views=ViewFile.Read(root,compilation).ToArray();
var maui=trees.SelectMany(t=>t.GetRoot().DescendantNodes().OfType<MethodDeclarationSyntax>())
    .Where(m=>m.Modifiers.Any(SyntaxKind.StaticKeyword) && m.Identifier.ValueText=="CreateMauiApp" && m.ReturnType.ToString().EndsWith("MauiApp")).ToHashSet();
foreach(var tree in trees) {
    var model=models[tree];
    var syntax=tree.GetRoot();
    var types=syntax.DescendantNodes().OfType<BaseTypeDeclarationSyntax>().ToArray();
    var entry=syntax.DescendantNodes().OfType<MethodDeclarationSyntax>().Any(maui.Contains) ||
        maui.Count==0 && syntax.DescendantNodes().Any(n=>n is GlobalStatementSyntax ||
        n is MethodDeclarationSyntax m && m.Identifier.ValueText=="Main" && m.Modifiers.Any(SyntaxKind.StaticKeyword));
    var startup=views.FirstOrDefault(v=>v.Startup && FileOf(v.Owner)==tree.FilePath);
    if(startup!=null) entry=true;
    var wiring=false;
    foreach(var item in types) {
        if(item.BaseList==null) continue;
        foreach(var parent in item.BaseList.Types){
            var symbol=model.GetTypeInfo(parent.Type).Type;
            var relation=symbol?.TypeKind==TypeKind.Interface && item is not InterfaceDeclarationSyntax?"implements":"inherits";
            Link(parent,symbol,relation,relation+" "+parent.Type,true);
        }
    }
    foreach(var syntaxNode in syntax.DescendantNodes()) {
        switch(syntaxNode) {
            case IdentifierNameSyntax id when id.Parent is not BaseTypeSyntax:
                if(model.GetSymbolInfo(id).Symbol is INamedTypeSymbol type)
                    Link(id,type,"import","reference "+type.Name,true);
                break;
            case BaseObjectCreationExpressionSyntax creation:
                if(model.GetOperation(creation) is IObjectCreationOperation op && op.Type!=null){
                    construction.Add((creation,op));
                    if(creation.Parent is EqualsValueClauseSyntax {Parent:VariableDeclaratorSyntax variable} &&
                       model.GetDeclaredSymbol(variable) is ISymbol instance) Bind(localTypes,instance,op.Type);
                }
                break;
            case AssignmentExpressionSyntax assignment when assignment.IsKind(SyntaxKind.SimpleAssignmentExpression):
                if(model.GetSymbolInfo(assignment.Left).Symbol is ISymbol lhs && assignment.Right is BaseObjectCreationExpressionSyntax)
                    Bind(localTypes,lhs,model.GetTypeInfo(assignment.Right).Type);
                break;
            case InvocationExpressionSyntax call:
                var generic=(call.Expression as MemberAccessExpressionSyntax)?.Name as GenericNameSyntax;
                if(generic!=null && generic.Identifier.ValueText is "AddScoped" or "AddSingleton" or "AddTransient"
                    or "TryAddScoped" or "TryAddSingleton" or "TryAddTransient"){
                    var argsList=generic.TypeArgumentList.Arguments.Select(a=>model.GetTypeInfo(a).Type).ToArray();
                    if(argsList.Length is 1 or 2 && argsList[0] is ITypeSymbol service){
                        var implementation=argsList.Last();
                        if(argsList.Length==1 && call.ArgumentList.Arguments.Count>0)
                            implementation=model.GetTypeInfo(call.ArgumentList.Arguments[0].Expression).Type;
                        if(implementation!=null && FileOf(implementation)!=null){
                            wiring=true;
                            Bind(registrations,service,implementation);
                            Link(call,implementation,"wires",generic.ToString()+"()");
                        }
                    }
                }else invocations.Add(call);
                break;
        }
    }
    if(entry||wiring) roots.Add(tree.FilePath);
    var phase=entry||wiring?"composition":types.All(t=>t is InterfaceDeclarationSyntax or EnumDeclarationSyntax)?"compile":"runtime";
    nodes.Add(new {id=tree.FilePath,path=tree.FilePath,sub=Path.GetFileName(tree.FilePath),
        label=Path.GetFileNameWithoutExtension(tree.FilePath), phase, entry,
        info=string.Join(", ",types.Select(t=>t.Identifier.ValueText))});
}

// Relate explicit constructor arguments to the fields that receive them.
foreach(var (site,op) in construction) {
    var isSetup=roots.Contains(site.SyntaxTree.FilePath) || site.Ancestors().Any(n=>
        n is ConstructorDeclarationSyntax or FieldDeclarationSyntax ||
        n is MethodDeclarationSyntax method && method.Identifier.ValueText is "OnLaunched" or "OnStartup" or "CreateWindow");
    var edge=Link(site,op.Type,isSetup?"creates":"calls",op.Type!.Name+Arguments(site.ArgumentList));
    foreach(var arg in op.Arguments) {
        if(arg.Parameter is not { } param || FileOf(param.Type)==null) continue;
        var value=arg.Value;
        while(value is IConversionOperation conversion) value=conversion.Operand;
        var member=value is ILocalReferenceOperation local ? local.Local : (ISymbol?)null;
        var impl=Concrete(value.Type,member);
        if(impl==null || FileOf(impl)==null) continue;
        if(edge!=null && isSetup && (param.Type.TypeKind==TypeKind.Interface || param.Type.IsAbstract || registrations.ContainsKey(param.Type))){
            edge.constructorName=op.Type.Name;
            (edge.injections??=new()).Add(param.Name);
            (edge.implementations??=new())[param.Name]=impl.Name;
        }
        foreach(var decl in op.Constructor?.DeclaringSyntaxReferences ?? []) {
            var ctor=decl.GetSyntax();
            var model=models[ctor.SyntaxTree];
            foreach(var assign in ctor.DescendantNodes().OfType<AssignmentExpressionSyntax>()){
                if(SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(assign.Right).Symbol,param)
                    && model.GetSymbolInfo(assign.Left).Symbol is ISymbol field)
                    Bind(localTypes,field,impl);
            }
        }
    }
}

string? ReturnLabel(IMethodSymbol target){
    var result=target.ReturnType;
    if(result is INamedTypeSymbol named && named.Name is "Task" or "ValueTask" &&
       named.ContainingNamespace.ToDisplayString()=="System.Threading.Tasks"){
        if(named.TypeArguments.Length==0) return null;
        result=named.TypeArguments[0];
    }
    return target.ReturnsVoid || result.TypeKind==TypeKind.Error ? null : Display(result);
}
var resolved = new Dictionary<InvocationExpressionSyntax,IMethodSymbol>();
IMethodSymbol? MethodFor(InvocationExpressionSyntax call) {
    var info=models[call.SyntaxTree].GetSymbolInfo(call);
    if(info.Symbol is IMethodSymbol method) return method;
    // Framework assemblies may be absent. Only use the explicit generic
    // type of a DI factory when a single source member matches the call.
    var model=models[call.SyntaxTree];
    if(info.CandidateSymbols.IsEmpty && call.Expression is MemberAccessExpressionSyntax access){
        var receiver=access.Expression;
        if(receiver is IdentifierNameSyntax id && model.GetSymbolInfo(id).Symbol is ILocalSymbol local &&
            local.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is VariableDeclaratorSyntax {Initializer.Value:{} initializer} decl &&
            decl.SyntaxTree==call.SyntaxTree && decl.Span.End<=call.SpanStart){
            var scope=decl.Ancestors().OfType<BlockSyntax>().FirstOrDefault();
            if(scope!=null && !scope.DescendantNodes().OfType<AssignmentExpressionSyntax>().Any(a=>
                a.SpanStart<call.SpanStart && SymbolEqualityComparer.Default.Equals(model.GetSymbolInfo(a.Left).Symbol,local)))
                receiver=initializer;
        }
        if(receiver is InvocationExpressionSyntax {Expression:MemberAccessExpressionSyntax {Name:GenericNameSyntax factory} site} &&
           factory.TypeArgumentList.Arguments.Count==1 &&
           (factory.Identifier.ValueText is "GetRequiredService" or "GetService" ||
            factory.Identifier.ValueText=="CreateInstance" && site.Expression.ToString().Split('.').Last()=="ActivatorUtilities") &&
           model.GetTypeInfo(factory.TypeArgumentList.Arguments[0]).Type is INamedTypeSymbol type){
            var methods=type.GetMembers(access.Name.Identifier.ValueText).OfType<IMethodSymbol>()
                .Where(m=>!m.IsStatic && m.Parameters.Length==call.ArgumentList.Arguments.Count && FileOf(m)!=null).ToArray();
            if(methods.Length==1) return methods[0];
        }
    }
    // Missing UI framework references can leave a single source candidate.
    return info.CandidateSymbols.Length==1 && info.CandidateSymbols[0] is IMethodSymbol candidate &&
        FileOf(candidate)!=null && candidate.Parameters.Length==call.ArgumentList.Arguments.Count ? candidate : null;
}
foreach(var call in invocations){
    var model=models[call.SyntaxTree];
    var method=MethodFor(call);
    if(method==null) continue;
    var target=method;
    var receiver=(call.Expression as MemberAccessExpressionSyntax)?.Expression;
    var contract=method.ContainingType;
    var implementation=Concrete(contract,receiver==null?null:model.GetSymbolInfo(receiver).Symbol);
    if(contract.TypeKind==TypeKind.Interface && implementation is INamedTypeSymbol concrete &&
        concrete.FindImplementationForInterfaceMember(method) is IMethodSymbol actual)
        target=actual;
    resolved[call]=target;
    var label=call.Expression+Arguments(call.ArgumentList);
    var edge=Link(call,target,"calls",label);
    if(edge==null) continue;
    edge.methodKey=target.OriginalDefinition.ToDisplayString();
    if(!SymbolEqualityComparer.Default.Equals(target,method)){
        edge.declaredTarget=FileOf(method);
        edge.resolvedCall=target.ContainingType.Name+"."+target.Name+Arguments(call.ArgumentList);
    }
    edge.returnType=ReturnLabel(target);
}
// Activity entry points come from source event subscriptions and delegate arguments.
// Only walk project-local method bodies. Nested delegates are separate actions.
var actions = new List<object>();
// Revisit an action with alternate branch choices. Each replay owns its call
// stack and local values, so a returned boolean constrains the caller's path.
void AddAction(SyntaxNode site, string title, SyntaxNode body, string? origin=null, int? sourceLine=null, bool entryPoint=false) {
    const int pathLimit=64, stepLimit=240;
    var pending=new Queue<int[]>();
    pending.Enqueue([]);
    var pathsFound=new List<ActionPath>();
    var limited=false;
    var partial=false;
    while(pending.Count>0 && pathsFound.Count<pathLimit){
        var prefix=pending.Dequeue();
        var choices=new List<int>();
        var steps=new List<Edge>();
        var conditions=new List<string>();
        var effects=new List<string>();
        var stack=new HashSet<ISymbol>(SymbolEqualityComparer.Default);
        var values=new Dictionary<ISymbol,bool>(SymbolEqualityComparer.Default);
        var thrown=false;
        var booleanContext=true;
        var decisionDepth=int.MaxValue;
        var equal=new Dictionary<string,string>();
        var excluded=new HashSet<(string,string)>();
        var origins=new Dictionary<ISymbol,int>(SymbolEqualityComparer.Default);
        void HandlerBranch(){
            if(stack.Count>=decisionDepth) return;
            effects.Clear();
            decisionDepth=stack.Count;
        }
        int work=0;
        bool Stop(){
            if(thrown) return true;
            if(++work<=6000 && steps.Count<stepLimit) return false;
            limited=true;
            return true;
        }
        int Pick(int count){
            int n=choices.Count;
            int selected=n<prefix.Length?prefix[n]:0;
            if(n>=prefix.Length){
                for(int i=1;i<count;i++){
                    if(pending.Count+pathsFound.Count+1>=pathLimit){limited=true;break;}
                    pending.Enqueue([..choices,i]);
                }
            }
            choices.Add(selected);
            return selected;
        }
        void Mark(SyntaxNode node,string type,string label){
            var file=node.SyntaxTree.FilePath;
            steps.Add(new Edge(file,file,type,label,Line(node)));
            if(type=="decision") conditions.Add(label);
            else if(stack.Count==0 || stack.Count==decisionDepth || type=="throw") effects.Add(label);
        }
        string Describe(SyntaxNode node){
            // Do not export arbitrary string constants in conditions.
            var text=node.ReplaceNodes(node.DescendantNodesAndSelf().OfType<ExpressionSyntax>()
                .Where(x=>x is InterpolatedStringExpressionSyntax || x is LiteralExpressionSyntax {Token.Value:string}),
                (x,_)=>SyntaxFactory.IdentifierName("…")).WithoutTrivia().NormalizeWhitespace().ToString().ReplaceLineEndings(" ");
            return text.Length>90?text[..87]+"…":text;
        }
        ISymbol? Local(ExpressionSyntax e) => e is IdentifierNameSyntax ?
            models[e.SyntaxTree].GetSymbolInfo(e).Symbol as ILocalSymbol ??
            (ISymbol?)(models[e.SyntaxTree].GetSymbolInfo(e).Symbol as IParameterSymbol) : null;
        void Store(ISymbol? key,bool? result){
            if(key==null) return;
            if(result.HasValue) values[key]=result.Value;
            else values.Remove(key);
        }
        bool Test(ExpressionSyntax expr){
            var before=steps.Count;
            var known=Eval(expr);
            HandlerBranch();
            if(thrown) return false;
            // Keep mutually exclusive literal comparisons in a frame consistent.
            string? subject=null, literal=null;
            bool equality=true;
            if(expr is BinaryExpressionSyntax cmp && cmp.Right is LiteralExpressionSyntax &&
               cmp.Left is IdentifierNameSyntax or MemberAccessExpressionSyntax &&
               (cmp.IsKind(SyntaxKind.EqualsExpression)||cmp.IsKind(SyntaxKind.NotEqualsExpression))){
                subject=cmp.Left.ToString();
                literal=cmp.Right.ToString();
                equality=cmp.IsKind(SyntaxKind.EqualsExpression);
                if(equal.TryGetValue(subject,out var prior)) known=(prior==literal)==equality;
                else if(excluded.Contains((subject,literal))) known=!equality;
            }
            var result=known??(Pick(2)==0);
            if(subject!=null && literal!=null){
                if(result==equality) equal[subject]=literal;
                else excluded.Add((subject,literal));
            }
            if(!known.HasValue){
                var operand=expr is PrefixUnaryExpressionSyntax neg && neg.IsKind(SyntaxKind.LogicalNotExpression)?neg.Operand:expr;
                var flag=operand==expr?result:!result;
                var key=Local(operand);
                int index=key!=null && origins.TryGetValue(key,out var origin)?origin:
                    operand is InvocationExpressionSyntax or AwaitExpressionSyntax && steps.Count>before?steps.Count-1:-1;
                if(index>=0 && steps[index].label=="bool")
                    steps[index]=steps[index] with {label=flag?"true":"false"};
                Store(key,flag);
            }
            Mark(expr,"decision",Describe(expr)+" → "+(result?"true":"false"));
            return result;
        }
        bool? Call(InvocationExpressionSyntax call){
            if(call.Expression is MemberAccessExpressionSyntax member) Eval(member.Expression);
            var inputs=call.ArgumentList.Arguments.Select(a=>Eval(a.Expression)).ToArray();
            if(Stop()) return null;
            if(!resolved.TryGetValue(call,out var target) || FileOf(target) is not string dest ||
               target.MethodKind==MethodKind.DelegateInvoke){
                if(entryPoint && stack.Count==0 && call.Parent is ExpressionStatementSyntax or AwaitExpressionSyntax){
                    Mark(call,"effect",Describe(call.Expression)+"()");
                }
                return null;
            }
            var source=call.SyntaxTree.FilePath;
            var declaration=target.OriginalDefinition.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax();
            var name=target.ContainingType.Name+"."+target.Name;
            steps.Add(new Edge(source,dest,"calls",name+Arguments(call.ArgumentList),Line(call)));
            if(stack.Count==0 || stack.Count==decisionDepth) effects.Add(target.Name+"()");
            var result=ReturnLabel(target);
            bool? returned=null;
            if(declaration is MethodDeclarationSyntax or LocalFunctionStatementSyntax && stack.Count<14 && stack.Add(target.OriginalDefinition)){
                var outer=values;
                var previous=booleanContext;
                var priorEqual=equal;
                var priorExcluded=excluded;
                equal=new();
                excluded=new();
                booleanContext=result=="bool";
                values=new(SymbolEqualityComparer.Default);
                var parameters=target.OriginalDefinition.Parameters;
                for(int i=0;i<inputs.Length && i<parameters.Length;i++){
                    var named=call.ArgumentList.Arguments[i].NameColon?.Name.Identifier.ValueText;
                    Store(named==null?parameters[i]:parameters.FirstOrDefault(p=>p.Name==named),inputs[i]);
                }
                if(declaration.ChildNodes().OfType<BlockSyntax>().FirstOrDefault() is {} methodBlock) Walk(methodBlock,out returned);
                else if(declaration.ChildNodes().OfType<ArrowExpressionClauseSyntax>().FirstOrDefault() is {} arrow) returned=Eval(arrow.Expression);
                values=outer;
                booleanContext=previous;
                equal=priorEqual;
                excluded=priorExcluded;
                stack.Remove(target.OriginalDefinition);
            }else partial=true;
            if(thrown || result==null) return null;
            if(result=="bool" && returned.HasValue) result=returned.Value?"true":"false";
            steps.Add(new Edge(dest,source,"return",result,declaration==null?1:Line(declaration)));
            return result=="true"?true:result=="false"?false:null;
        }
        bool? Eval(SyntaxNode? node){
            if(node==null || Stop()) return null;
            switch(node){
                case AnonymousFunctionExpressionSyntax or LocalFunctionStatementSyntax: return null;
                case LiteralExpressionSyntax {Token.Value:bool flag}: return flag;
                case IdentifierNameSyntax id:
                    return Local(id) is {} key && values.TryGetValue(key,out var v)?v:null;
                case InvocationExpressionSyntax call: return Call(call);
                case PostfixUnaryExpressionSyntax post when post.IsKind(SyntaxKind.PostIncrementExpression)||post.IsKind(SyntaxKind.PostDecrementExpression):
                    if(entryPoint && stack.Count==0) Mark(post,"effect",Describe(post));
                    return null;
                case AwaitExpressionSyntax wait: return Eval(wait.Expression);
                case ParenthesizedExpressionSyntax p: return Eval(p.Expression);
                case PrefixUnaryExpressionSyntax neg when neg.IsKind(SyntaxKind.LogicalNotExpression): return !Eval(neg.Operand);
                case BinaryExpressionSyntax b when b.IsKind(SyntaxKind.LogicalAndExpression): return Test(b.Left)&&Test(b.Right);
                case BinaryExpressionSyntax b when b.IsKind(SyntaxKind.LogicalOrExpression): return Test(b.Left)||Test(b.Right);
                case BinaryExpressionSyntax b when b.IsKind(SyntaxKind.EqualsExpression)||b.IsKind(SyntaxKind.NotEqualsExpression):
                    var l=Eval(b.Left); var r=Eval(b.Right);
                    return l.HasValue && r.HasValue ? (l==r)==b.IsKind(SyntaxKind.EqualsExpression):null;
                case ConditionalExpressionSyntax c:
                    // Skip presentation-only alternatives in nested non-boolean expressions.
                    if(!booleanContext && !c.DescendantNodes().OfType<InvocationExpressionSyntax>().Any(i=>resolved.TryGetValue(i,out var m) && FileOf(m)!=null)
                       && !c.DescendantNodes().OfType<ThrowExpressionSyntax>().Any()){
                        partial=true;
                        return null;
                    }
                    return Eval(Test(c.Condition)?c.WhenTrue:c.WhenFalse);
                case SwitchExpressionSyntax sw:
                    Eval(sw.GoverningExpression);
                    if(sw.Arms.Count==0) return null;
                    HandlerBranch();
                    var arm=sw.Arms[Pick(sw.Arms.Count)];
                    Mark(arm,"decision",Describe(sw.GoverningExpression)+" matches "+Describe(arm.Pattern)+" (line "+Line(arm)+")");
                    if(arm.WhenClause!=null) partial=true;
                    return Eval(arm.Expression);
                case VariableDeclaratorSyntax d:
                    var symbol=models[d.SyntaxTree].GetDeclaredSymbol(d);
                    var start=steps.Count;
                    Store(symbol,Eval(d.Initializer?.Value));
                    if(symbol!=null && steps.Count>start && steps[^1].label=="bool" &&
                        d.Initializer?.Value is InvocationExpressionSyntax or AwaitExpressionSyntax) origins[symbol]=steps.Count-1;
                    return null;
                case AssignmentExpressionSyntax a:
                    var value=Eval(a.Right);
                    var assigned=a.Left.ToString();
                    equal.Remove(assigned);
                    excluded.RemoveWhere(pair=>pair.Item1==assigned);
                    if(Local(a.Left) is {} variable) origins.Remove(variable);
                    Store(Local(a.Left),value);
                    if(!thrown && a.Parent is ExpressionStatementSyntax && (stack.Count==0 || conditions.Count>0))
                        Mark(a,"effect","Set "+Describe(a.Left)+(value.HasValue?" = "+(value.Value?"true":"false"):""));
                    return value;
                case ThrowExpressionSyntax t:
                    Eval(t.Expression); Mark(t,"throw","Throw "+Describe(t.Expression)); thrown=true; return null;
            }
            foreach(var child in node.ChildNodes()) Eval(child);
            return null;
        }
        bool Walk(StatementSyntax stmt,out bool? returned){
            returned=null;
            if(Stop()) return true;
            switch(stmt){
                case BlockSyntax block:
                    foreach(var s in block.Statements) if(Walk(s,out returned)) return true;
                    return false;
                case IfStatementSyntax guard:
                    var branch=Test(guard.Condition)?guard.Statement:guard.Else?.Statement;
                    return branch!=null && Walk(branch,out returned);
                case SwitchStatementSyntax sw:
                    Eval(sw.Expression);
                    HandlerBranch();
                    var hasDefault=sw.Sections.Any(s=>s.Labels.Any(l=>l is DefaultSwitchLabelSyntax));
                    var index=Pick(sw.Sections.Count+(hasDefault?0:1));
                    if(index==sw.Sections.Count){
                        Mark(sw,"decision",Describe(sw.Expression)+" → no match");
                        return false;
                    }
                    var section=sw.Sections[index];
                    Mark(section,"decision",Describe(sw.Expression)+" → "+string.Join(" / ",section.Labels.Select(Describe))+" (line "+Line(section)+")");
                    foreach(var s in section.Statements){
                        if(s is BreakStatementSyntax) break;
                        if(Walk(s,out returned)) return true;
                    }
                    return false;
                case ReturnStatementSyntax ret:
                    returned=Eval(ret.Expression);
                    if(stack.Count==0 && !thrown) Mark(ret,"effect",ret.Expression==null?"Return":"Return "+Describe(ret.Expression));
                    return true;
                case ThrowStatementSyntax t:
                    Eval(t.Expression); Mark(t,"throw",t.Expression==null?"Rethrow":"Throw "+Describe(t.Expression)); thrown=true; return true;
                case BreakStatementSyntax or ContinueStatementSyntax: return true;
                case LocalFunctionStatementSyntax: return false;
                case UsingStatementSyntax u:
                    Eval(u.Declaration); Eval(u.Expression); return Walk(u.Statement,out returned);
                case TryStatementSyntax t:
                    partial=true;
                    // The throw site of an external failure is unknown. Show the
                    // catch body as an alternative without fabricating a call site.
                    var route=Pick(1+t.Catches.Count);
                    if(t.Catches.Count>0){
                        HandlerBranch();
                        if(route==0) Mark(t,"decision","Try block · line "+Line(t));
                        else {
                            var clause=t.Catches[route-1];
                            Mark(clause,"decision","Catch "+(clause.Declaration?.Type.ToString()??"exception")+" · line "+Line(clause));
                        }
                    }
                    var exit=Walk(route==0?t.Block:t.Catches[route-1].Block,out returned);
                    if(t.Finally!=null){
                        var pendingThrow=thrown;
                        thrown=false;
                        Walk(t.Finally.Block,out _);
                        thrown|=pendingThrow;
                    }
                    return exit;
                case ForEachStatementSyntax or ForStatementSyntax or WhileStatementSyntax or DoStatementSyntax:
                    partial=true;
                    foreach(var child in stmt.ChildNodes()){
                        if(child is StatementSyntax loop) Walk(loop,out _);
                        else Eval(child);
                    }
                    return false;
                default: Eval(stmt); return thrown;
            }
        }
        if(body is CompilationUnitSyntax unit){
            foreach(var global in unit.Members.OfType<GlobalStatementSyntax>())
                if(Walk(global.Statement,out _)) break;
        }else if(body is MethodDeclarationSyntax or LocalFunctionStatementSyntax){
            if(body.ChildNodes().OfType<BlockSyntax>().FirstOrDefault() is {} block) Walk(block,out _);
            else if(body.ChildNodes().OfType<ArrowExpressionClauseSyntax>().FirstOrDefault() is {} arrow){
                Eval(arrow.Expression);
                if(entryPoint && !thrown && (models[body.SyntaxTree].GetDeclaredSymbol(body) as IMethodSymbol)?.ReturnsVoid!=true)
                    Mark(arrow,"effect","Return "+Describe(arrow.Expression));
            }
        }else if(body is StatementSyntax statement) Walk(statement,out _);
        else {
            Eval(body);
            if(entryPoint && !thrown && (models[body.SyntaxTree].GetTypeInfo(body).Type?.SpecialType!=SpecialType.System_Void))
                Mark(body,"effect","Return "+Describe(body));
        }
        if(steps.Count==0 && entryPoint){
            var empty=body is BlockSyntax {Statements.Count:0} or MethodDeclarationSyntax {Body.Statements.Count:0};
            Mark(body,"effect",empty?"Empty handler":"No resolved steps");
            if(!empty) partial=true;
        }
        if(steps.Count==0) continue;
        var label=string.Join(" → ",effects.TakeLast(3));
        if(effects.Count>=2 && effects[^1]=="Return" && effects[^2].StartsWith("Set "))
            label=effects[^2]+" → Return";
        if(label.Length==0 && conditions.Count>0)
            label=string.Join(" → ",steps.Where(e=>e.type=="effect" || e.type=="calls").TakeLast(2).Select(e=>e.label));
        pathsFound.Add(new ActionPath(label.Length>0?label:"End of handler",conditions,steps));
    }
    if(pathsFound.Count==0) return;
    actions.Add(new {name=title,from=origin??site.SyntaxTree.FilePath,to=body.SyntaxTree.FilePath,line=sourceLine??Line(site),
        steps=pathsFound[0].steps,paths=pathsFound.Count>1?pathsFound:null,limited,partial});
}

foreach(var view in views){
    if(FileOf(view.Owner) is not string code) continue;
    nodes.Add(new {id=view.Path,path=view.Path,sub=Path.GetFileName(view.Path),label=Path.GetFileName(view.Path),
        phase="composition",entry=false,info=view.Owner.Name});
    edges.Add(new Edge(code,view.Path,"wires","Load "+Path.GetFileName(view.Path),1));
    if(view.Root.Attribute("StartupUri") is {} uri){
        var destination=Path.GetRelativePath(root,Path.Combine(root,Path.GetDirectoryName(view.Path)??"",uri.Value));
        if(views.Any(v=>v.Path==destination))
            edges.Add(new Edge(view.Path,destination,"creates","Open "+uri.Value,ViewFile.Line(uri)));
    }
    foreach(var (site,type) in view.Templates(compilation)){
        if(FileOf(type) is {} page)
            edges.Add(new Edge(view.Path,page,"creates","Load "+type.Name,ViewFile.Line(site)));
    }
    var handlers=view.Events().Select(e=>(e.Binding,e.Caption,Handler:(SyntaxNode)e.Handler));
    foreach(var (binding,caption,handler) in handlers.Concat(view.Commands(compilation))){
        var line=ViewFile.Line(binding);
        var target=handler.SyntaxTree.FilePath;
        edges.Add(new Edge(view.Path,target,"wires",binding.Name.LocalName+" → "+binding.Value,line){binding=true});
        edges.Add(new Edge(view.Path,target,"callback",caption+" → "+binding.Value+(binding.Name.LocalName.EndsWith("Command")?"":"()"),line));
        AddAction(handler,caption,handler,view.Path,line,true);
    }
}
foreach(var tree in trees){
    var model=models[tree];
    var unit=tree.GetCompilationUnitRoot();
    var endpoints=unit.DescendantNodes().OfType<InvocationExpressionSyntax>()
        .Select(c=>(call:c,route:Routes.Endpoint(c,model))).Where(x=>x.route!=null).ToArray();
    foreach(var (call,route) in endpoints) AddAction(call,route!.Value.Label,route.Value.Body,entryPoint:true);
    var webHost=endpoints.Length>0 || unit.DescendantNodes().OfType<InvocationExpressionSyntax>()
        .Any(c=>c.Expression.ToString().EndsWith("WebApplication.CreateBuilder") || c.Expression.ToString().EndsWith(".MapControllers"));
    if(!webHost && unit.Members.OfType<GlobalStatementSyntax>().FirstOrDefault() is {} first)
        AddAction(first,"Run "+Path.GetFileName(tree.FilePath),unit,entryPoint:true);
    foreach(var method in unit.DescendantNodes().OfType<MethodDeclarationSyntax>()){
        if(!webHost && maui.Count==0 && method.Identifier.ValueText=="Main" && method.Modifiers.Any(SyntaxKind.StaticKeyword))
            AddAction(method,"Main()",method,entryPoint:true);
        foreach(var route in Routes.Controller(method,model).Distinct())
            AddAction(method,route,method,entryPoint:true);
    }
    foreach(var registration in unit.DescendantNodes().OfType<InvocationExpressionSyntax>())
        foreach(var (label,handler) in Handlers.ConsoleActions(registration,model,creationSites))
            AddAction(registration,label,handler,entryPoint:true);
    foreach(var node in tree.GetRoot().DescendantNodes()){
        if(node is AssignmentExpressionSyntax sub && sub.IsKind(SyntaxKind.AddAssignmentExpression)){
            if(sub.Right is AnonymousFunctionExpressionSyntax lambda)
                AddAction(sub,sub.Left.ToString(),lambda.Body);
            else if(model.GetSymbolInfo(sub.Right).Symbol is IMethodSymbol handler &&
                    handler.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax() is MethodDeclarationSyntax decl)
                AddAction(sub,handler.Name,decl);
        }
        if(node is not ArgumentSyntax argument || argument.Parent?.Parent is not InvocationExpressionSyntax button)
            continue;
        if(MethodFor(button) is not IMethodSymbol helper || FileOf(helper)==null) continue;
        var argsList=button.ArgumentList.Arguments;
        var index=argsList.IndexOf(argument);
        if(index<0 || index>=helper.Parameters.Length || helper.Parameters[index].Type.TypeKind!=TypeKind.Delegate) continue;
        SyntaxNode? body=argument.Expression is AnonymousFunctionExpressionSyntax anon ? anon.Body :
            (model.GetSymbolInfo(argument.Expression).Symbol as IMethodSymbol)?.DeclaringSyntaxReferences.FirstOrDefault()?.GetSyntax();
        if(body==null) continue;
        var variable=button.Ancestors().OfType<VariableDeclaratorSyntax>().FirstOrDefault()?.Identifier.ValueText;
        var title=variable??helper.Name+" · "+Line(button);
        // Use only a short UI caption from a text parameter, never arbitrary argument values.
        if(helper.Parameters.Length>0 && helper.Parameters[0].Name.ToLowerInvariant() is "text" or "caption" or "label" or "title"){
            var text=argsList[0].Expression;
            if(text is InvocationExpressionSyntax translate && translate.ArgumentList.Arguments.Count>0)
                text=translate.ArgumentList.Arguments[0].Expression;
            if(text is LiteralExpressionSyntax literal && literal.IsKind(SyntaxKind.StringLiteralExpression)
                && literal.Token.ValueText.Length is >0 and <=48) title=literal.Token.ValueText;
        }
        AddAction(button,title,body);
    }
}
Console.Write(JsonSerializer.Serialize(new { nodes, edges, actions, meta=new { language="C#",project=root,files=nodes.Count } },
    new JsonSerializerOptions{DefaultIgnoreCondition=JsonIgnoreCondition.WhenWritingNull}));

record Edge(string from,string to,string type,string label,int line) {
    public bool dash => type is "import" or "implements" or "inherits";
    public bool? binding {get;set;}
    public string? constructorName {get;set;}
    public List<string>? injections {get;set;}
    public Dictionary<string,string>? implementations {get;set;}
    public string? methodKey {get;set;}
    public string? resolvedCall {get;set;}
    public string? declaredTarget {get;set;}
    public string? returnType {get;set;}
}

record ActionPath(string label,List<string> conditions,List<Edge> steps);
