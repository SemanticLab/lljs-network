"""Rebuild assets/network.js from the Semantic Lab wikibase.

    uv run --no-project --with pillow python scripts/build_network.py

Who and what is in the graph:

  shrines       the Brooklyn places classed as shrines in the atlas checkout (../linked-jazz-lljs-map)
  interviewees  the people interviewed in the project's transcripts
  musicians     other people with a statement that joins them to one of those shrines and evidence
                that they made music (Wikidata, or the project's own statements)
  performers    people the newspapers report on stage at a shrine who are let in by the press rule
                (below) and for whom nothing says they were musicians: comedians, dancers, MCs

The press rule: someone known only from the newspaper research is let in when a newspaper item reports
them performing at one of the shrines AND they either have a Wikidata id or are reported at two or more
of the shrines. That leaves out the many names that appear once, in one advertisement.

Relationships are the statements on the wikibase between those people and those shrines, with their
direction, dates and roles. Each one lists the blocks of text it cites: interview passages in full, and
for newspaper items the summary held on the wikibase (articles are in copyright and are not reproduced;
advertisements are given as printed, with their image).

Reads the wikibase, Wikidata (occupations, descriptions, portraits) and the public block texts. Writes
assets/network.js, assets/maps/ and assets/portraits/. Nothing is written to the wikibase.
Pillow is only needed to cut map details for shrines that do not have one yet (or all, with --maps).
"""
import argparse, concurrent.futures, datetime, html, io, json, re, shutil, time, urllib.parse, urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
parser.add_argument("--atlas", type=Path, default=ROOT.parent / "linked-jazz-lljs-map", help="checkout of the atlas")
parser.add_argument("--maps", action="store_true", help="cut every map detail again, not only the missing ones")
parser.add_argument("--portraits", action="store_true", help="fetch every portrait the atlas does not hold again, not only the missing ones")
args = parser.parse_args()
atlas, assets, CACHE = args.atlas, ROOT / "assets", ROOT / "build" / "texts"

SEMLAB = "https://query.semlab.io/proxy/wdqs/bigdata/namespace/wdq/sparql"
# Wikidata is read from the QLever mirror: it answers batches of hundreds of ids in seconds, where
# Wikidata's own query service sends an unnamed client away for a quarter of an hour.
WIKIDATA = "https://qlever.dev/api/wikidata"
WIKIDATA_PREFIXES = """PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
"""
ORAL, PRESS = "Q18807", "Q53134"                # the oral-history project and the newspapers project
TRANSCRIPT, BLOCK, PERSON, ADVERT, SHRINE, BROOKLYN = "Q1960", "Q2013", "Q1", "Q53135", "Q18806", "Q21520"
STRUCTURAL = {"P1", "P11", "P21", "P24", "P26", "P77", "P125", "P251"}
MUSIC_TOGETHER = ("P35", "P36", "P37")          # in music group with, played with, played under
MUSICAL = re.compile(r"musician|singer|vocalist|pianist|guitarist|drummer|trumpeter|bassist|saxophonist|trombonist|clarinetist|"
                     r"percussionist|bandleader|organist|vibraphonist|flautist|flutist|composer|songwriter|conductor|violinist|cellist|rapper", re.I)
MUSICAL_WORDS = re.compile(MUSICAL.pattern + r"|\bband\b|orchestra|\btrio\b|quartet|quintet|combo|\bsax\b|saxophon|trumpet|\bdrums?\b|\bpiano\b|"
                           r"\borgan\b|\bbass\b|guitar|vocal|songstress|crooner|blues|jazz|calypso|\bchoir\b|\bsoprano\b|\btenor\b|baritone", re.I)
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def get(url, agent, form=None, binary=False):
    for attempt in range(6):
        try:
            data = urllib.parse.urlencode(form).encode() if form else None
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers={"User-Agent": agent, "Accept": "image/*" if binary else "application/sparql-results+json"}), timeout=180) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503) or attempt == 5:
                raise
            wait = int(e.headers.get("retry-after") or 5 * 2 ** attempt)
            if binary and wait > 60:
                raise                   # a picture is not worth a long wait; the page links to it instead
            print(f"  {urllib.parse.urlsplit(url).netloc} answered {e.code}; waiting {wait}s", flush=True)
            time.sleep(wait)


def ask(query, endpoint=SEMLAB, agent="semlab-data-process"):        # the wikibase's firewall wants that name
    for attempt in range(4):
        try:
            if endpoint == WIKIDATA:
                rows = json.loads(get(endpoint, agent, {"query": WIKIDATA_PREFIXES + query}))["results"]["bindings"]
            else:
                rows = json.loads(get(endpoint + "?format=json&query=" + urllib.parse.quote(query), agent))["results"]["bindings"]
            break
        except (json.JSONDecodeError, TimeoutError, OSError) as e:      # the query service now and then stops mid-answer
            if attempt == 3:
                raise
            print(f"  answer cut short ({type(e).__name__}); asking again", flush=True)
            time.sleep(10)
    time.sleep(1)
    return [{k: v["value"] for k, v in row.items()} for row in rows]


def chunks(ids, n):
    ids = sorted(ids, key=lambda q: int(q[1:]))
    return [ids[i:i + n] for i in range(0, len(ids), n)]


qid = lambda uri: uri.rsplit("/", 1)[-1]
values = lambda ids: " ".join("wd:" + q for q in ids)


def when(iso, precision=11):
    """A date as precisely as it was recorded: 9 Feb 1952, Feb 1952, 1952, 1950s."""
    y, m, d = int(iso[:4]), int(iso[5:7]), int(iso[8:10])
    p = int(precision or 11)
    return f"{d} {MONTHS[m - 1]} {y}" if p >= 11 else f"{MONTHS[m - 1]} {y}" if p == 10 else str(y) if p == 9 else f"{y // 10 * 10}s"


def clean(text):
    """A block's text for display: the working marks left in a few transcripts are dropped."""
    t = html.unescape(text).replace("‡", "").replace("\r", "").replace(" ", " ")
    t = re.sub(r"^\s*↓\[\d+\]\s*", "", t)
    t = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in t.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def block_text(url):
    """The public text of one block (its P20 file), kept under build/ between runs."""
    m = re.search(r"/texts/(Q\d+)/([^/]+)\.txt$", url)
    if not m:
        return ""
    path = CACHE / m.group(1) / (m.group(2) + ".txt")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_bytes(get(url, "semlab-data-process"))
        except Exception as e:                                           # one missing text must not stop the build
            print(f"  no text for {url}: {e}")
            return ""
    return path.read_text(encoding="utf-8")


def map_projection(annotation, width, height):
    """Inverse of the atlas's order-one fit, scaled to the local scan."""
    points = [(*f["properties"]["resourceCoords"], *f["geometry"]["coordinates"]) for f in annotation["body"]["features"]]
    mx, my, mlon, mlat = [sum(col) / len(col) for col in zip(*points)]
    centered = [(x - mx, y - my, lon - mlon, lat - mlat) for x, y, lon, lat in points]
    xx, xy, yy, xl, yl, xt, yt = [sum(row[i] * row[j] for row in centered) for i, j in [(0, 0), (0, 1), (1, 1), (0, 2), (1, 2), (0, 3), (1, 3)]]
    det = xx * yy - xy * xy
    a, b = (yy * xl - xy * yl) / det, (xx * yl - xy * xl) / det
    c, d = (yy * xt - xy * yt) / det, (xx * yt - xy * xt) / det
    source = annotation["target"]["source"]

    def pixel(lon, lat):
        lon, lat = lon - mlon, lat - mlat
        x = mx + (lon * d - lat * b) / (a * d - b * c)
        y = my + (lat * a - lon * c) / (a * d - b * c)
        return round(x * width / source["width"]), round(y * height / source["height"])
    return pixel


# ---------------------------------------------------------------- the shrines, from the atlas
catalog = json.loads((atlas / "data/brooklyn_jazz_sites.json").read_text())
shrines = {s["qid"]: s for s in catalog["sites"] if "shrine" in s["kind"]}
portraits = json.loads((atlas / "data/people_portraits.json").read_text())
# Asked for as a pattern, then narrowed to the atlas's list: a VALUES list of a hundred shrines sends the
# query service down a plan that runs past its time limit.
SHRINES = f"?shrine wdt:P1 wd:{SHRINE} ; wdt:P11 wd:{ORAL} ; wdt:P125 wd:{BROOKLYN} ."
print(f"{len(shrines)} shrines in the atlas", flush=True)

# ---------------------------------------------------------------- every statement between a shrine and a person
properties = {qid(r["p"]): r["l"] for r in ask('SELECT ?p ?l WHERE { ?p a wikibase:Property ; rdfs:label ?l . FILTER(LANG(?l) = "en") }')}
# (who is a person is asked on its own: joined into the statements query it runs past the service's time limit)
persons = {qid(r["p"]) for r in ask(f"SELECT ?p WHERE {{ ?p wdt:P1 wd:{PERSON} }}")}
statements = {}
for direction, pattern in (("to", "?st ?ps ?shrine . ?person ?claim ?st ."), ("from", "?shrine ?claim ?st . ?st ?ps ?person . FILTER(isIRI(?person))")):
    for r in ask(f"""SELECT ?st ?ps ?shrine ?person WHERE {{ {SHRINES} {pattern}
        FILTER(STRSTARTS(STR(?claim), "http://base.semlab.io/prop/P")) FILTER(STRSTARTS(STR(?ps), "http://base.semlab.io/prop/statement/P")) }}"""):
        prop = qid(r["ps"])
        if prop in STRUCTURAL or qid(r["person"]) not in persons or qid(r["shrine"]) not in shrines:
            continue
        person, shrine = qid(r["person"]), qid(r["shrine"])
        statements[r["st"]] = {"person": person, "shrine": shrine, "pid": prop, "source": person if direction == "to" else shrine,
                               "target": shrine if direction == "to" else person, "quals": defaultdict(list), "blocks": set()}
for r in ask(f"""SELECT ?st ?pq ?v ?prec ?vl WHERE {{ {SHRINES} {{ ?st ?ps ?shrine }} UNION {{ ?shrine ?claim ?st }}
    ?st ?pq ?v . FILTER(STRSTARTS(STR(?pq), "http://base.semlab.io/prop/qualifier/P"))
    OPTIONAL {{ ?st ?pqv ?node . ?node wikibase:timeValue ?v ; wikibase:timePrecision ?prec }}
    OPTIONAL {{ ?v rdfs:label ?vl . FILTER(LANG(?vl) = "en") }} }}"""):
    if r["st"] in statements:
        is_time = re.match(r"-?\d{4}-\d\d-\d\dT", r["v"])
        statements[r["st"]]["quals"][qid(r["pq"])].append((r["v"], when(r["v"], r.get("prec")) if is_time else r.get("vl") or r["v"], bool(is_time)))
blocks = {}
for r in ask(f"""SELECT ?st ?block ?n ?doc ?img WHERE {{ {SHRINES} {{ ?st ?ps ?shrine }} UNION {{ ?shrine ?claim ?st }}
    ?st prov:wasDerivedFrom ?ref . ?ref pr:P26 ?block . ?block wdt:P24 ?doc . OPTIONAL {{ ?block wdt:P17 ?n }} OPTIONAL {{ ?block wdt:P200 ?img }} }}"""):
    if r["st"] in statements:
        statements[r["st"]]["blocks"].add(qid(r["block"]))
        blocks.setdefault(qid(r["block"]), {"doc": qid(r["doc"]), "n": r.get("n", ""), "img": r.get("img")})
print(f"{len(statements)} statements join them to {len({s['person'] for s in statements.values()})} people, citing {len(blocks)} blocks", flush=True)

# the documents those blocks belong to
docs = {}
for part in chunks({b["doc"] for b in blocks.values()}, 250):
    for r in ask(f"""SELECT ?doc ?label ?proj ?class ?date ?prec ?paper ?url WHERE {{ VALUES ?doc {{ {values(part)} }} ?doc rdfs:label ?label . FILTER(LANG(?label) = "en")
        OPTIONAL {{ ?doc wdt:P11 ?proj }} OPTIONAL {{ ?doc wdt:P1 ?class }}
        OPTIONAL {{ ?doc p:P98 ?ds . ?ds psv:P98 ?dv . ?dv wikibase:timeValue ?date ; wikibase:timePrecision ?prec }}
        OPTIONAL {{ ?doc wdt:P103 ?pp . ?pp rdfs:label ?paper . FILTER(LANG(?paper) = "en") }} OPTIONAL {{ ?doc wdt:P249 ?url }} }}"""):
        d = docs.setdefault(qid(r["doc"]), {"label": r["label"], "projects": set(), "classes": set()})
        if "proj" in r: d["projects"].add(qid(r["proj"]))
        if "class" in r: d["classes"].add(qid(r["class"]))
        for k in ("date", "prec", "paper", "url"):
            if k in r: d.setdefault(k, r[k])
for b in blocks.values():
    d = docs.get(b["doc"], {"label": b["doc"], "projects": set(), "classes": set()})
    b["press"] = PRESS in d["projects"]
    if b["press"]:
        paper = re.sub(r"^The | \(New York, N\.Y\.\)$", "", d.get("paper", "Newspaper"))
        b["name"] = paper + (", " + when(d["date"], d.get("prec")) if d.get("date") else "") + (" · advertisement" if ADVERT in d["classes"] else "")
        b["sort"] = (1, d.get("date", ""), b["n"])
        b["url"] = d.get("url")
    else:
        b["name"] = re.sub(r"\s+Weeksville Oral History$", "", d["label"]) + " · block " + b["n"]
        b["sort"] = (0, d["label"], b["n"].zfill(6))

# ---------------------------------------------------------------- the people
interviews = defaultdict(list)
for r in ask(f"""SELECT ?doc ?label ?p WHERE {{ ?doc wdt:P1 wd:{TRANSCRIPT} ; wdt:P11 wd:{ORAL} ; wdt:P13 ?p ; rdfs:label ?label . FILTER(LANG(?label) = "en")
    FILTER EXISTS {{ ?b wdt:P24 ?doc ; wdt:P1 wd:{BLOCK} }} }}"""):
    if re.fullmatch(r"Q\d+", qid(r["p"])):
        interviews[qid(r["p"])].append({"id": qid(r["doc"]), "name": re.sub(r"\s+Weeksville Oral History$", "", r["label"])})
played_together = {qid(r["p"]) for r in ask(f"SELECT DISTINCT ?p WHERE {{ VALUES ?prop {{ {' '.join('wdt:' + p for p in MUSIC_TOGETHER)} }} {{ ?p ?prop ?o }} UNION {{ ?o ?prop ?p }} }}")}

candidates = {s["person"] for s in statements.values()} | set(interviews)
people = {}
for part in chunks(candidates, 250):
    for r in ask(f"""SELECT ?p ?label ?desc ?wd ?thumb WHERE {{ VALUES ?p {{ {values(part)} }} ?p rdfs:label ?label . FILTER(LANG(?label) = "en")
        OPTIONAL {{ ?p schema:description ?desc . FILTER(LANG(?desc) = "en") }} OPTIONAL {{ ?p wdt:P8 ?wd }} OPTIONAL {{ ?p wdt:P3 ?thumb }} }}"""):
        p = people.setdefault(qid(r["p"]), {"name": r["label"]})
        for k in ("desc", "wd", "thumb"):
            if k in r and (k != "wd" or re.fullmatch(r"Q\d+", r[k])): p.setdefault(k, r[k])

# what Wikidata says about those who are linked to it
wikidata = defaultdict(lambda: defaultdict(list))
for part in chunks({p["wd"] for p in people.values() if "wd" in p}, 200):
    for r in ask(f"""SELECT ?item ?k ?v WHERE {{ VALUES ?item {{ {values(part)} }}
        {{ ?item wdt:P106 ?o . ?o rdfs:label ?v . FILTER(LANG(?v) = "en") BIND("occupation" AS ?k) }}
        UNION {{ ?item wdt:P136 ?g . ?g rdfs:label ?v . FILTER(LANG(?v) = "en") BIND("genre" AS ?k) }}
        UNION {{ ?item wdt:P1303 ?i . ?i rdfs:label ?v . FILTER(LANG(?v) = "en") BIND("instrument" AS ?k) }}
        UNION {{ ?item schema:description ?v . FILTER(LANG(?v) = "en") BIND("desc" AS ?k) }}
        UNION {{ ?item wdt:P18 ?v . BIND("image" AS ?k) }} }}""", WIKIDATA, "lljs-network-build/1.0"):
        wikidata[qid(r["item"])][r["k"]].append(r["v"])

performed = defaultdict(set)            # person -> shrines with a "performed at" statement
press_performed = defaultdict(set)      # the same, counting only statements that cite a newspaper item
for s in statements.values():
    if s["pid"] == "P68" and s["source"] == s["person"]:
        performed[s["person"]].add(s["shrine"])
        if any(blocks[b]["press"] for b in s["blocks"]):
            press_performed[s["person"]].add(s["shrine"])


def admit(q):
    """(type, evidence) for someone who is not an interviewee, or None when nothing lets them in."""
    p = people[q]
    facts = wikidata.get(p.get("wd"), {})
    occupations = " ".join(facts.get("occupation", []))
    jazz_genre = any(re.search(r"jazz|bebop|hard bop|swing music|big band", g, re.I) for g in facts.get("genre", []))
    if re.search(r"\bjazz\b", occupations, re.I):
        return "musician", "Wikidata records a jazz musician occupation."
    if jazz_genre and (facts.get("instrument") or MUSICAL.search(occupations)):
        return "musician", "Wikidata records a jazz genre and a musical occupation or instrument."
    if re.search(r"\bjazz (?:musician|singer|vocalist|pianist|guitarist|drummer|trumpeter|bassist|saxophonist|trombonist|bandleader|percussionist)\b", " ".join(facts.get("desc", [])), re.I):
        return "musician", "The linked Wikidata description identifies a jazz musician."
    if q in performed and q in played_together and (not p.get("wd") or MUSICAL.search(occupations)):
        return "musician", "Project statements record a shrine performance and playing with other musicians."
    n = len(press_performed.get(q, ()))
    if n and (p.get("wd") or n >= 2):
        where = f"performances at {n} shrines" if n > 1 else "a performance at a shrine"
        if MUSICAL.search(occupations) or facts.get("instrument"):
            return "musician", f"Wikidata records a musical occupation or instrument, and newspapers report {where}."
        if MUSICAL_WORDS.search(p.get("desc", "")):
            return "musician", f"Newspapers report {where}, and the project's description of them names a musical role."
        return "performer", f"Newspapers report {where}." + (" Linked to Wikidata." if p.get("wd") else "")
    return None


(assets / "portraits").mkdir(parents=True, exist_ok=True)
(assets / "maps").mkdir(parents=True, exist_ok=True)
fetched, failed = 0, []


def bundle(q, url):
    """Keep a copy of a portrait the atlas does not hold: 200 pixels square, like the atlas's own.

    A file already in assets/portraits is kept as it is; --portraits fetches them all again. When the
    picture cannot be fetched or read, the page links to it where it is."""
    global fetched
    target = assets / "portraits" / (q + ".webp")
    local = "assets/portraits/" + q + ".webp"
    if target.exists() and not args.portraits:
        return local
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return url
    try:
        time.sleep(0.5)                 # one at a time, unhurried: these are other people's servers
        image = Image.open(io.BytesIO(get(url, "lljs-network-build/1.0", binary=True)))
        image = ImageOps.exif_transpose(image).convert("RGB")
        ImageOps.fit(image, (200, 200), Image.Resampling.LANCZOS, centering=(0.5, 0.3)).save(target, quality=78)
    except Exception as e:              # a missing file, a refusal, something that is not a picture
        failed.append(f"{people[q]['name']} ({type(e).__name__})")
        return local if target.exists() else url
    fetched += 1
    return local
nodes = {}
for q in sorted(candidates):
    verdict = None if q not in people else admit(q)
    if q not in interviews and not verdict:
        continue
    p = people[q]
    n = nodes[q] = {"id": q, "name": p["name"], "type": "interviewee" if q in interviews else verdict[0]}
    if q in interviews:
        n["interviews"] = sorted(interviews[q], key=lambda d: d["name"])
    if verdict:
        n["musicianEvidence"] = verdict[1]
    facts = wikidata.get(p.get("wd"), {})
    if p.get("wd"):
        n["wikidata"] = p["wd"]
    description = (facts.get("desc") or [""])[0] or p.get("desc", "")
    if description:
        n["description"] = description
    photo = portraits.get(q, {})
    if photo.get("local") and (atlas / photo["local"]).is_file():       # a portrait the atlas already holds
        target = assets / "portraits" / (q + ".webp")
        if not target.exists() or target.read_bytes() != (atlas / photo["local"]).read_bytes():
            shutil.copyfile(atlas / photo["local"], target)
        n["photo"] = "assets/portraits/" + q + ".webp"
        n["credit"] = "https://commons.wikimedia.org/wiki/File:" + photo["commonsFile"] if photo.get("commonsFile") else photo["url"]
    elif p.get("thumb"):
        n["photo"] = n["credit"] = p["thumb"].replace("http://", "https://", 1)
        n["photo"] = bundle(q, n["photo"])
    elif facts.get("image"):
        name = urllib.parse.unquote(facts["image"][0].rsplit("/", 1)[-1])
        n["photo"] = bundle(q, "https://commons.wikimedia.org/wiki/Special:FilePath/" + urllib.parse.quote(name, safe="") + "?width=400")
        n["credit"] = "https://commons.wikimedia.org/wiki/File:" + urllib.parse.quote(name.replace(" ", "_"), safe="")
if fetched or failed:
    print(f"portraits fetched: {fetched}" + (f" | not fetched, left as links: {', '.join(failed)}" if failed else ""))

# ---------------------------------------------------------------- the shrines as nodes, with a detail of the 1950 map
pixel = scan = None
for q, s in shrines.items():
    n = nodes[q] = {"id": q, "name": s["name"], "type": "shrine", "address": s["address"], "aliases": s["also_called"],
                    "start": s["wikibase"]["start_year"], "end": s["wikibase"]["end_year"]}
    if s.get("press"):
        n["press"] = {k: s["press"][k] for k in ("performers", "from", "to", "items")}
    if s.get("timeline"):
        n["timeline"] = s["timeline"]
    target = assets / "maps" / (q + ".webp")
    if s["latitude"] is not None and s["longitude"] is not None and (args.maps or not target.exists()):
        try:
            from PIL import Image
        except ImportError:
            print(f"  no map detail for {s['name']}: run with --with pillow to cut it")
        else:
            if scan is None:
                scan = Image.open(atlas / "data/default.jpg")
                pixel = map_projection(json.loads((atlas / "data/geo_ref.json").read_text()), *scan.size)
            x, y = pixel(s["longitude"], s["latitude"])
            if 0 <= x < scan.width and 0 <= y < scan.height:
                scan.crop((x - 400, y - 150, x + 400, y + 150)).resize((640, 240), Image.Resampling.LANCZOS).save(target, quality=72)
    if target.exists() and s["latitude"] is not None:
        n["map"] = "assets/maps/" + q + ".webp"
for folder, keep in (("maps", {q for q, n in nodes.items() if n.get("map")}), ("portraits", {q for q, n in nodes.items() if str(n.get("photo", "")).startswith("assets/")})):
    for file in (assets / folder).glob("*.webp"):
        if file.stem not in keep:
            file.unlink()               # a place or person no longer in the graph, or merged into another item

# ---------------------------------------------------------------- relationships
edges = defaultdict(lambda: {"details": set(), "blocks": set()})
for s in statements.values():
    if s["person"] not in nodes:
        continue
    parts = []
    for pid, items in sorted(s["quals"].items(), key=lambda kv: properties.get(kv[0], kv[0])):
        items = sorted(set(items))
        shown = [label for _, label, _ in items]
        if items[0][2] and len(items) > 4:      # a run of dates: say how many and from when to when
            shown = [f"{len(items)} dates, {items[0][1]} to {items[-1][1]}"]
        parts.append(f"{properties.get(pid, pid)}: {', '.join(dict.fromkeys(shown))}")
    e = edges[s["source"], s["pid"], s["target"]]
    if parts:
        e["details"].add("; ".join(parts))
    e["blocks"] |= s["blocks"]
relations = [{"source": src, "target": dst, "label": properties.get(pid, pid), "pid": pid, "details": sorted(info["details"]),
              "blocks": [[b, blocks[b]["name"]] for b in sorted(info["blocks"], key=lambda b: blocks[b]["sort"])]}
             for (src, pid, dst), info in sorted(edges.items())]

# ---------------------------------------------------------------- the text of every cited block
cited = sorted({b for r in relations for b, _ in r["blocks"]})
urls = {}
for part in chunks(cited, 300):
    for r in ask(f"SELECT ?b ?url WHERE {{ VALUES ?b {{ {values(part)} }} ?b wdt:P20 ?url }}"):
        urls[qid(r["b"])] = r["url"]
with concurrent.futures.ThreadPoolExecutor(8) as pool:
    texts = dict(zip(urls, pool.map(block_text, urls.values())))
passages = {b: clean(t) for b, t in texts.items() if t.strip()}
press = {}
for b in cited:
    if blocks[b]["press"]:
        press[b] = {k: v for k, v in (("url", blocks[b].get("url")), ("img", blocks[b].get("img"))) if v}
print(f"text found for {len(passages)} of {len(cited)} cited blocks ({len(press)} of them newspaper items)")

output = {"date": datetime.date.today().isoformat(), "passages": passages, "press": press,
          "nodes": sorted(nodes.values(), key=lambda n: n["name"].casefold()), "edges": relations}
(assets / "network.js").write_text("window.JAZZ_NETWORK = " + json.dumps(output, ensure_ascii=False, separators=(",", ":")) + ";\n")
kinds = Counter(n["type"] for n in nodes.values())
pairs = {frozenset((r["source"], r["target"])) for r in relations}
print(", ".join(f"{v} {k}s" for k, v in sorted(kinds.items())), f"| {len(relations)} relationships between {len(pairs)} pairs |",
      f"{(assets / 'network.js').stat().st_size / 1e6:.2f} MB")
