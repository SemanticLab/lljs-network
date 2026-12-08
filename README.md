# Linking Lost Jazz Shrines

Open [index.html](index.html) directly in a browser. The graph, portraits, and small maps are bundled locally. The full network opens first. Scroll over the graph to zoom around the pointer and drag to pan. Shrine and person names reflow into the available space. Focus view adds relationship names to the edges. Select any shrine in the list below the graph to open its direct connections, including shrines with no qualifying edges. Search accepts names, shrine aliases, and Semantic Lab QIDs.

Select a relationship to read what it rests on in the details panel. When several sources support the same statement, use the selector to switch between them. An interview passage is given in full. A newspaper article is given as the summary held on the Wikibase, because the articles are in copyright; an advertisement is given as printed, with its image. Each source links to its own Wikibase block.

## Data

The snapshot in `assets/network.js` was built from the Semantic Lab wikibase on 8 December 2026. It holds 26 interviewees, 97 jazz shrines, 381 other musicians and 33 performers, joined by 1,494 distinct subject–property–object relationships between 1,127 person–shrine pairs. Of those relationships 447 rest on newspaper items alone and 90 on both an interview and a newspaper item. It carries the text of 505 interview passages and 633 newspaper items.

- Shrines are the entries of the atlas (`../linked-jazz-lljs-map/data/brooklyn_jazz_sites.json`) with `shrine` among their kinds: the project's shrines located in Brooklyn. Each shrine's record gives its years of press coverage and links to its page on the [shrine timelines](https://semlab.io/lljs-shrines/).
- Interviewees are the people named as interviewee (P13) on the project's processed interview transcripts. Each person has one node, and being an interviewee takes precedence over the other classes.
- Musicians are other people with a statement that joins them to one of the shrines, and evidence that they made music: a jazz musician occupation on Wikidata, a jazz genre plus an instrument or musical occupation, a Wikidata description of a jazz musician, or project statements of performing at a shrine and playing with others.
- People known only from the newspaper research are let in by a narrower rule, so that the graph is not buried under names that appear once in one advertisement: a newspaper item must report them performing at a shrine, and they must either have a Wikidata id or be reported at two or more shrines. Those with a musical occupation on Wikidata, or a musical role in the project's description of them, are musicians; the rest (comedians, dancers, masters of ceremonies, a few proprietors who appeared on their own bills) are shown as performers. Each record states the basis for inclusion.
- Edges keep the property and direction of the Wikibase statements. Repeated statements of the same triple share one relationship and keep their distinct sets of qualifiers; a long run of dates is given as a count and a span. A statement holds its dates and its sources together, so a date shown on a relationship is supported by one of its sources, not necessarily by each of them. The graph does not derive relationships from co-mentions.
- The inspector links to the project records, the source blocks, portrait sources and the live SPARQL statements for each pair. Historical map details use the georeferenced 1950 Gross map from the atlas.

Shrines of the project outside Brooklyn (the Harlem Baby Grand, Club 845 in the Bronx and others) are not in the atlas and so not in the graph.

## Rebuilding the snapshot

The supplied snapshot is enough to run the explorer. To rebuild it, with the atlas checked out as a sibling folder:

```sh
uv run --no-project --with pillow python scripts/build_network.py
```

Use `--atlas PATH` for another location. The builder asks the wikibase for every statement between the atlas's shrines and people, their qualifiers and sources; asks the QLever mirror of Wikidata for occupations, descriptions and portraits; and fetches the public text of each cited block (kept under `build/` between runs). It writes `assets/network.js`, cuts a map detail for any shrine that lacks one (`--maps` cuts them all again) and copies the portraits the atlas holds; any other portrait is fetched once from the Semantic Lab, Linked Jazz or Wikimedia Commons and kept in `assets/portraits/` at 200 pixels square (`--portraits` fetches them all again). Each person's record links to where the portrait came from. Refresh the atlas first (`scripts/refresh-wikibase.py` there) so that shrine names, addresses and press figures are current. Nothing is written to the wikibase.

The map projection is adapted from the Semantic Lab atlas under the [MIT license](scripts/atlas-license.txt). The 1950 map is held by the [American Geographical Society Library](https://collections.lib.uwm.edu/digital/collection/agdm/id/29508). Images retain their source-specific credits.
