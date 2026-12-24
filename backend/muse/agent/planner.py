"""Turn "Collect 50 editorial illustrations" into a search strategy.

Planning is deterministic and explainable: the request is matched against the
live category tree, then expanded into phrases per source.  When the first
round runs dry, ``expand`` proposes new queries from styles not tried yet and
from the tags of images the job has already accepted.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from ..ai.analyzer import CategoryNode, Objective, has_term
from ..ai.vocabulary import EMERGENT

VERBS = re.compile(r"\b(please|can you|could you|i want|i need|collect|find|get|gather|download|search|look|show|build|create|make|explore|discover|start|expand|grow|continuously|"
                   r"constantly|always|keep|collecting|expanding|me|my|for|some|a few|many|lots of|good|great|best|high[- ]quality|premium|different|"
                   r"various|types?|kinds?|styles?|references?|examples?|images?|pictures?|pics|inspiration|library|collection|visual|the|of|and|to|"
                   r"with|a|an|new|more|high[- ]resolution)\b", re.I)
# The command in front of the subject: "please find me some", "create a collection of".
LEAD = re.compile(r"^(?:\W*\b(?:please|can you|could you|i want|i need|collect|find|get|gather|download|search for|look for|show|build|create|make|explore|discover|start|expand|"
                  r"grow|me|my|for|some|a few|many|lots of|good|great|best|high[- ]quality|premium|new|more|a|an|the|(?:collection|set|library|series) of)\b)+\W*", re.I)
TAIL = re.compile(r"(?:\W+(?:(?:for|as|and)\W+)?(?:references?|examples?|inspiration|ideas|me|please))*\W*$", re.I)
GENERIC = set("illustration photograph photography photo picture image poster design graphic print drawing painting artwork art interface screen icon pattern texture render "
              "style work piece from by in on at with and or the of a an old modern".split())
CONTINUOUS = re.compile(r"\b(continuous(?:ly)?|constantly|keep (?:expanding|collecting|adding|growing)|every (?:day|night|week|hour)|ongoing|always)\b", re.I)
VARIETY = re.compile(r"\b(different|various|variety|types|kinds|styles|diverse|range of|all sorts)\b", re.I)
NUMBER = re.compile(r"(?<![\w.#-])(\d{1,3}(?:,\d{3})+|\d+)(?!\s*(?:s\b|th\b|st\b|nd\b|rd\b|px|x\d|x \d|k\b|%))(?![\w-])")
WORD_NUMBERS = {"dozen": 12, "fifty": 50, "hundred": 100, "thousand": 1000}

MEDIUM = {"Illustrations": "illustration", "Digital-Art": "illustration", "Concept-Art": "illustration", "Photography": "photography",
          "Graphic-Design": "design", "Patterns": "design", "Icons": "design", "Textures": "photography", "UI-UX": "ui"}
ALLIED = {"Illustrations": ("Digital-Art", "Concept-Art"), "Digital-Art": ("Illustrations", "Concept-Art", "3D-Rendering"),
          "Concept-Art": ("Illustrations", "Digital-Art"), "Graphic-Design": ("Illustrations",), "Patterns": ("Textures", "Graphic-Design"),
          "Textures": ("Patterns",), "3D-Rendering": ("Digital-Art",), "Icons": ("Graphic-Design",), "UI-UX": (), "Photography": (),
          "Motion-Design": ("Illustrations", "Digital-Art")}
NOUN = {"Illustrations": "illustration", "Photography": "photography", "Graphic-Design": "graphic design", "UI-UX": "user interface",
        "Digital-Art": "digital art", "Concept-Art": "concept art", "Motion-Design": "motion graphics", "Textures": "texture",
        "Patterns": "pattern", "Icons": "icons", "3D-Rendering": "3d render"}

# Phrases that find each kind of image. The first entries matter most.
PHRASES: dict[str, list[str]] = {
    "Illustrations": ["illustration", "book illustration", "magazine illustration", "watercolor illustration", "ink drawing", "vector illustration"],
    "Illustrations/Editorial": ["editorial illustration", "magazine illustration", "satirical cartoon", "caricature", "political cartoon", "magazine cover art"],
    "Illustrations/Flat": ["flat design illustration", "flat vector illustration"],
    "Illustrations/Minimal": ["minimalist illustration", "minimal line drawing"],
    "Illustrations/Geometric": ["geometric illustration", "cubist drawing"],
    "Illustrations/Hand-Drawn": ["pencil drawing", "ink sketch", "charcoal drawing"],
    "Illustrations/Watercolour": ["watercolor painting", "watercolour illustration", "gouache"],
    "Illustrations/Vector": ["vector illustration", "vector art"],
    "Illustrations/Japanese": ["ukiyo-e", "japanese woodblock print", "japanese illustration", "shin-hanga"],
    "Illustrations/Indian": ["mughal miniature", "indian miniature painting", "rajput painting", "kalighat painting"],
    "Illustrations/Vintage": ["vintage illustration", "wood engraving", "victorian illustration", "antique engraving"],
    "Illustrations/Surrealism": ["surreal illustration", "surrealist drawing"],
    "Illustrations/Comic": ["comic art", "comic strip", "webcomic"],
    "Illustrations/Character-Design": ["character design", "character illustration"],
    "Photography": ["photography", "portrait photograph", "landscape photography", "street photography", "architecture photography"],
    "Photography/Portrait": ["portrait photography", "portrait photograph"],
    "Photography/Fashion": ["fashion photography", "fashion model photograph"],
    "Photography/Cinematic": ["cinematic photography", "moody night photography", "dramatic light photograph", "neon night street"],
    "Photography/Street": ["street photography", "candid street photo"],
    "Photography/Architecture": ["architecture photography", "modern architecture"],
    "Photography/Product": ["product photography", "still life product"],
    "Photography/Lifestyle": ["lifestyle photography", "people at home"],
    "Photography/Landscape": ["landscape photography", "mountain landscape"],
    "Photography/Black-and-White": ["black and white photography", "monochrome portrait"],
    "Photography/Editorial": ["photojournalism", "documentary photography"],
    "Graphic-Design": ["graphic design", "poster design", "vintage advertisement", "typography", "packaging"],
    "Graphic-Design/Posters": ["vintage poster", "travel poster", "art nouveau poster", "exhibition poster"],
    "Graphic-Design/Typography": ["typography", "type specimen", "lettering"],
    "Graphic-Design/Packaging": ["packaging design", "matchbox label", "fruit crate label"],
    "Graphic-Design/Branding": ["brand identity", "logo design"],
    "Graphic-Design/Swiss-Design": ["swiss poster", "international typographic style"],
    "Graphic-Design/Retro": ["vintage advertisement", "retro advertising", "trade card"],
    "Graphic-Design/Experimental": ["constructivism poster", "avant-garde graphic design"],
    "UI-UX": ["user interface design", "dashboard design", "app screenshot", "web design"],
    "UI-UX/Dashboards": ["dashboard", "analytics dashboard", "admin dashboard"],
    "UI-UX/Mobile-Apps": ["mobile app interface", "app screenshot"],
    "UI-UX/Websites": ["website design", "web page design"],
    "UI-UX/SaaS": ["web application interface", "software dashboard"],
    "UI-UX/Design-Systems": ["ui kit", "wireframe"],
    "Digital-Art": ["digital art", "fractal art", "generative art"], "Concept-Art": ["concept art", "matte painting"],
    "Motion-Design": ["storyboard", "motion graphics"], "Textures": ["texture", "paper texture"], "Patterns": ["seamless pattern", "ornament pattern", "textile pattern"],
    "Icons": ["icon set", "pictogram"], "3D-Rendering": ["blender render", "3d rendering"]}

# Wikimedia Commons categories, checked to exist. They lead to large, well
# described groups of files without using the search service.
COMMONS: dict[str, list[str]] = {
    "Illustrations": ["Illustrations", "Magazine illustrations", "Book illustrations", "Ink drawings", "Botanical illustrations", "Children's book illustrations"],
    "Illustrations/Editorial": ["Magazine illustrations", "Caricatures", "Political cartoons", "Simplicissimus", "L'Assiette au Beurre", "Puck (magazine)",
                                "Magazine covers", "Le Rire", "Thomas Nast", "Honoré Daumier"],
    "Illustrations/Hand-Drawn": ["Pencil drawings", "Sketches", "Charcoal drawings", "Pen and ink drawings"],
    "Illustrations/Watercolour": ["Watercolor paintings"], "Illustrations/Japanese": ["Ukiyo-e", "Kawase Hasui"],
    "Illustrations/Indian": ["Mughal miniatures", "Raja Ravi Varma"],
    "Illustrations/Vintage": ["Engravings", "Wood engravings", "Book illustrations", "Aubrey Beardsley", "Arthur Rackham"],
    "Illustrations/Surrealism": ["Surrealist paintings", "Surrealism"], "Illustrations/Comic": ["Comics", "Comic strips", "Webcomics"],
    "Illustrations/Character-Design": ["Pepper&Carrot", "Concept art"],
    "Photography": ["Featured pictures of landscapes", "Featured pictures of people", "Street photography", "Architectural photography"],
    "Photography/Portrait": ["Featured pictures of people", "Quality images of people"], "Photography/Fashion": ["Fashion photographs", "Fashion photography"],
    "Photography/Cinematic": ["Night photography", "Long exposure photography", "Street photography", "Featured black and white photographs"],
    "Photography/Street": ["Street photography"], "Photography/Product": ["Product photography"],
    "Photography/Architecture": ["Architectural photography", "Featured pictures of architecture", "Quality images of architecture"],
    "Photography/Landscape": ["Featured pictures of landscapes", "Quality images of landscapes"],
    "Photography/Black-and-White": ["Featured black and white photographs", "Black and white photographs"], "Photography/Editorial": ["Photojournalism"],
    "Graphic-Design": ["Graphic design", "Posters", "Typography", "Packaging", "Advertisements"],
    "Graphic-Design/Posters": ["Posters", "Art Nouveau posters", "Art Deco posters", "Theatre posters", "Film posters", "Featured pictures of posters"],
    "Graphic-Design/Typography": ["Typography", "Lettering", "Type specimens", "Calligraphy"],
    "Graphic-Design/Packaging": ["Packaging", "Matchbox labels", "Matchbox labels of India", "Labels"],
    "Graphic-Design/Swiss-Design": ["Bauhaus"], "Graphic-Design/Retro": ["Advertisements", "Trade cards", "Mid-century modern", "Advertising posters"],
    "Graphic-Design/Experimental": ["Constructivism", "Bauhaus"],
    "UI-UX": ["Screenshots of free software", "Graphical user interfaces", "User interfaces", "Wireframes"],
    # Commons' "Dashboards" category is about cars.
    "UI-UX/Dashboards": ["Screenshots of free software", "Graphical user interfaces"],
    "UI-UX/Websites": ["Screenshots of free software"], "UI-UX/SaaS": ["Screenshots of free software"], "UI-UX/Design-Systems": ["Wireframes"],
    "Digital-Art": ["Digital art", "Fractal art"], "Concept-Art": ["Concept art"], "Motion-Design": ["Storyboards"],
    "Textures": ["Textures", "Paper textures"], "Patterns": ["Patterns", "Seamless patterns", "Textile patterns", "Ornaments"],
    "Icons": ["Pictograms", "Icon sets"], "3D-Rendering": ["3D computer graphics", "Blender Foundation"]}

# Museum catalogues respond best to one or two plain nouns.
MUSEUM: dict[str, list[str]] = {
    "Illustrations": ["illustration", "drawing", "caricature"], "Illustrations/Editorial": ["caricature", "satirical print", "Vanity Fair caricature", "magazine cover", "satire", "political cartoon", "magazine illustration", "book illustration"],
    "Illustrations/Japanese": ["ukiyo-e", "Hokusai", "Hiroshige"], "Illustrations/Indian": ["Mughal", "Rajput"], "Illustrations/Watercolour": ["watercolor"],
    "Illustrations/Hand-Drawn": ["sketch", "ink drawing"], "Illustrations/Vintage": ["engraving", "book illustration"],
    "Photography": ["photograph"], "Photography/Portrait": ["portrait photograph"], "Photography/Black-and-White": ["gelatin silver print"],
    "Graphic-Design": ["poster", "advertisement"], "Graphic-Design/Posters": ["poster", "Toulouse-Lautrec poster"], "Graphic-Design/Retro": ["trade card", "advertisement"],
    "Graphic-Design/Packaging": ["label"], "Patterns": ["textile pattern", "wallpaper", "ornament"]}


@dataclass
class Plan:
    objective: str
    target: int
    topic: str
    nodes: list[str]  # "Root" or "Root/Child"
    medium: str
    prompts: list[str]
    root: str | None
    allied: list[str]
    continuous: bool
    variety: bool
    queries: list[dict] = field(default_factory=list)  # {source, text}
    subject: str = ""  # the request in its own words, set when it names more than the folders do ("travel" posters)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Plan":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def as_objective(self) -> Objective:
        one = re.sub(r"^(\w{3,})s(?= of )", r"\1", self.subject) if " of " in self.subject else re.sub(r"s$", "", self.subject)
        exact = (self.subject, f"a {one}") if self.subject else ()
        return Objective(self.prompts, self.root, tuple(self.allied), exact)


def parse_target(text: str, default: int) -> tuple[int, str]:
    """(count, text without the count). Years such as 1920 are not counts."""
    for m in NUMBER.finditer(text):
        n = int(m.group(1).replace(",", ""))
        verbish = re.search(r"\b(collect|find|get|gather|download|need|want)\s+(?:me\s+)?(?:about\s+|around\s+|up to\s+)?$", text[: m.start()], re.I)
        if 0 < n <= 100_000 and (verbish or not 1400 <= n <= 2099):
            return n, (text[: m.start()] + " " + text[m.end():])
    for word, n in WORD_NUMBERS.items():
        if re.search(rf"\b(?:a |one )?{word}\b", text, re.I):
            return n, re.sub(rf"\b(?:a |one )?{word}\b", " ", text, flags=re.I)
    return default, text


def match_nodes(text: str, nodes: list[CategoryNode]) -> list[str]:
    """Categories named or implied by the request, most specific first."""
    low = " " + text.lower().replace("-", " ") + " "
    names = {n.id: n.name for n in nodes}
    roots, children = [], []
    for n in nodes:
        words = n.name.replace("-", " ").lower()
        singular = re.sub(r"s$", "", words)
        named = has_term(low, singular) or has_term(low, words)
        hinted = any(len(t) > 3 and has_term(low, t.lower().replace("-", " ")) for t in n.terms)
        if n.parent_id is None:
            if named or hinted:
                roots.append((not named, n.name))
        elif named or hinted:
            children.append((not named, f"{names.get(n.parent_id, '')}/{n.name}"))
    root_names = [r for _, r in sorted(roots)]
    # "editorial" exists under both Illustrations and Photography; the root decides.
    fitting = [c for _, c in sorted(children) if not root_names or c.split("/")[0] in root_names]
    return fitting[:4] or root_names[:3]


def make_plan(objective: str, nodes: list[CategoryNode], sources: list[str], default_target: int, target: int | None = None) -> Plan:
    count, rest = parse_target(objective, default_target)
    topic = " ".join(re.sub(r"[^\w\s&'#-]", " ", VERBS.sub(" ", rest)).split()).lower()
    if topic in ("design", "art", "creative", "artwork"):
        topic = ""  # "my visual design library" names no subject
    matched = match_nodes(rest, nodes) if topic else []
    variety = bool(VARIETY.search(objective)) or not topic
    root = matched[0].split("/")[0] if matched else None
    roots = list(dict.fromkeys(m.split("/")[0] for m in matched))
    if variety and matched and all("/" not in m for m in matched):
        matched = matched + [f"{r}/{n.name}" for r in roots for n in nodes
                             if n.parent_id is not None and next((x.name for x in nodes if x.id == n.parent_id), "") == r]
    if not matched:
        matched = ["Illustrations", "Photography", "Graphic-Design", "Patterns", "Digital-Art"] if not topic else []
        roots = matched
        root = matched[0] if matched else None
    by_path = {}
    names = {n.id: n for n in nodes}
    for n in nodes:
        by_path[n.name if n.parent_id is None else f"{names[n.parent_id].name}/{n.name}"] = n
    prompts: list[str] = []
    named = [m for m in matched if "/" in m]
    for path in named[:4] if named and not (variety and len(named) > 4) else roots or matched[:4]:
        if path in by_path:
            prompts += by_path[path].prompts
    noun = NOUN.get(root or "", "artwork")
    if topic and not variety:
        prompts.append(topic if any(w in topic for w in noun.split()) else f"{topic} {noun}")
    plan = Plan(objective, target or count, topic, matched, MEDIUM.get(root or "", "any"), list(dict.fromkeys(prompts)) or [topic or "an artwork"],
                root, list(dict.fromkeys([*ALLIED.get(root or "", ()), *roots[1:]])), bool(CONTINUOUS.search(objective)), variety)
    if topic and not variety and _beyond_folders(plan, [by_path[p] for p in plan.nodes if p in by_path]):
        plan.subject = TAIL.sub("", LEAD.sub("", " ".join(rest.split()))).lower()
    plan.queries = first_queries(plan, sources)
    return plan


def first_queries(plan: Plan, sources: list[str]) -> list[dict]:
    phrases: list[str] = []
    if plan.topic and len(plan.topic.split()) <= 6:
        phrases.append(plan.topic)
    for path in plan.nodes:
        phrases += PHRASES.get(path, [path.split("/")[-1].replace("-", " ").lower() + " " + NOUN.get(path.split("/")[0], "art")])[: 2 if plan.variety else 6]
    phrases = list(dict.fromkeys(phrases))
    out: list[dict] = []
    specific = _extra_words(plan)
    for source in sources:
        if source == "wikimedia":
            cats = [f"Category:{c}" for path in plan.nodes for c in COMMONS.get(path, [])[: 2 if plan.variety else 8]]
            # Words the categories do not cover ("cats", "1920s") make text search the better first step.
            texts = phrases[:4]
            words = plan.topic.split()
            named = [f"Category:{' '.join(words[i:]).capitalize()}" for i in range(max(0, len(words) - 1))][:3] if plan.subject and len(words) <= 5 else []
            chosen = [*named, *texts[:2], *cats, *texts[2:]] if specific or named else [*cats, *texts]
        elif source in ("met", "cleveland", "vam"):
            chosen = [q for path in plan.nodes for q in MUSEUM.get(path, [])[:8]] or phrases[:3]
            if specific:
                chosen = [plan.topic, *chosen]
        elif source == "openverse":
            chosen = phrases[:5]
        else:
            chosen = phrases[:6]
        out += [{"source": source, "text": t} for t in dict.fromkeys(chosen)]
    return out


def _beyond_folders(plan: Plan, nodes: list[CategoryNode]) -> bool:
    """Does the request narrow things down further than its folders?"""
    known = {_stem(w) for n in nodes for t in (n.name, *n.terms) for w in re.findall(r"\w+", t.lower())} | {_stem(w) for p in plan.nodes for w in re.findall(r"\w+", p.lower())} | GENERIC
    return any(len(w) > 2 and not w.isdigit() and _stem(w) not in known for w in re.findall(r"\w+", plan.topic))


def _stem(word: str) -> str:
    return re.sub(r"(?<=\w{3})s$", "", word)


def _extra_words(plan: Plan) -> list[str]:
    known = " ".join([*plan.nodes, *(p for n in plan.nodes for p in PHRASES.get(n, [])), NOUN.get(plan.root or "", "")]).lower().replace("-", " ")
    return [w for w in plan.topic.split() if len(w) > 2 and w.rstrip("s") not in known]


def expand(plan: Plan, sources: list[str], tried: set[tuple[str, str]], accepted_tags: Counter[str], limit: int = 8) -> list[dict]:
    """New directions once the current queries stop producing."""
    ideas: list[tuple[str, str]] = []  # (source or '*', text)
    for tag, n in accepted_tags.most_common(60):
        if n >= 2 and not re.search(r"\d{4}|files?|images?|uploaded|commons|pages|license|cc[- ]|pd[- ]|self|media|wiki|artworks? (with|without)", tag, re.I):
            ideas.append(("wikimedia", f"Category:{tag}"))
    roots = list(dict.fromkeys(p.split("/")[0] for p in plan.nodes)) or ([plan.root] if plan.root else [])
    for root in roots:
        specific = [p for p in plan.nodes if p.startswith(root + "/")]
        for path in [root, *specific]:
            ideas += [("wikimedia", f"Category:{c}") for c in COMMONS.get(path, [])] + [("*", p) for p in PHRASES.get(path, [])]
        for name in EMERGENT.get(root, {}):
            style = name.replace("-", " ").lower()
            lead = specific[0].split("/")[1].replace("-", " ").lower() + " " if specific and not plan.variety else ""
            ideas.append(("*", f"{style} {lead}{NOUN.get(root, 'art')}"))
    out: list[dict] = []
    for source, text in ideas:
        for s in [source] if source != "*" else [x for x in sources if x != "openverse"]:
            if s in sources and (s, text) not in tried and {"source": s, "text": text} not in out:
                out.append({"source": s, "text": text})
        if len(out) >= limit:
            break
    return out[:limit]
