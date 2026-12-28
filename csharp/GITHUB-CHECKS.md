# GitHub playback checks for 0.6.0

These are source scans of five individual project directories at pinned revisions. No application builds, source generators or application code ran. Counts include repeated bindings, inferred callbacks and partial traces. They measure discovery, not coverage.

| Project and scan directory | Actions before | Actions after | Playback check |
| --- | ---: | ---: | --- |
| [eShop Catalog API](https://github.com/dotnet/eShop/tree/f75cb1d7f56b6a65dbe0eb578a3e8317a542d6bd/src/Catalog.API) | 17 | 17 | GET /api/catalog/items v1.0 reaches CatalogApi.GetAllItems. Version 2 has a separate entry. |
| [eShop MAUI client](https://github.com/dotnet/eShop/tree/f75cb1d7f56b6a65dbe0eb578a3e8317a542d6bd/src/ClientApp) | 13 | 31 | Add to shopping bag reaches CustomerBasket.AddItemToBasket on the path where the item and basket exist. |
| [WeatherTwentyOne](https://github.com/davidortinau/WeatherTwentyOne/tree/4044b7c35459848af973db7e9e96f521b005d9ba/src/WeatherTwentyOne) | 14 | 19 | SelectUnits has distinct imperial, metric and hybrid bindings. The metric binding reaches Set Units. |
| [Flow Launcher](https://github.com/Flow-Launcher/Flow.Launcher/tree/68c71d2190de1c2f37fb3515048c2df95b300270/Flow.Launcher) | 129 | 213 | EscCommand at MainWindow.xaml line 54 reaches MainViewModel.ContextMenuSelected. Exactly one XAML event binding appears in composition. Runtime restores the full graph after leaving Actions. |
| [dotnet-outdated](https://github.com/dotnet-outdated/dotnet-outdated/tree/ef385b222e8bae5d6bbc187be651dc9b645784f1/src/DotNetOutdated) | 1 | 4 | RootCommand reaches Program.OnExecute via a delegate supplied to a constructor. |

To repeat a check, open the linked directory from the pinned checkout with Code Flow, select Actions and choose the indicated action. For a standalone scan, run `python3 scan.py /path/to/project --out /tmp/check.json` from the scanner directory and load that file in the visualizer. The regression tests in `test_csharp.py` use separate synthetic examples with different symbols.

Some traces reach exploration limits, including Flow Launcher's Escape handler. A returned interface call may remain unresolved when the implementation depends on runtime settings. Command bindings that change the source or use complex converters may be skipped.
