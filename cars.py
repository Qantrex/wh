"""Used cars for `wh cars`: the facts of a car ad, a market value from comparable ads, and the ranking. Pure Python
without network or database, like market.py; `wh` fetches the pages.

The market value: cars of the same make, model, fuel, engine power and door count (2-3 or 4-5), first registered within
YEARS years and driven within KM km of this one, each asking price moved to this car's year and km, then their weighted
median (the nearest cars count most). How much a year and 10,000 km are worth is measured on the ads of the search
itself. Checked on 2026-12-26 by valuing 4,300 real ads from the others: half were within 10 %
(common cars from 2013 on) to 24 % (cheap old coupés and cabrios) of their value. The spread of the comparable prices
says best how far off a value is, so the confidence rests on it."""
import collections
import datetime
import math
import re
import statistics

import market

YEARS, KM = 4, 80_000
POWER = (0.05, 0.30)                                       # how far the kW may be off: the same engine, then a similar one
MIN_COMPS = 3
# used while a search has too few ads to measure it: log price per year, per 10,000 km
SLOPE = (0.05, -0.03)
BANDS = ((0, 2000), (2000, 2006), (2006, 2011), (2011, 2016), (2016, 9999))

BODIES = {"cabrio": "2", "kompakt": "4", "bus": "12", "kombi": "5", "limousine": "6", "coupe": "9", "suv": "10"}
FUELS = {"benzin": "100001", "diesel": "100003", "elektro": "100004"}
GEARS = {"schalter": "180001", "automatik": "180004"}
BODY_LABEL = (("cabrio", "2"), ("klein-", "4"), ("bus", "12"), ("kombi", "5"), ("limousine", "6"), ("coup", "9"), ("suv", "10"))


def ps(kw):
    return round(kw * 1.35962) if kw else None


def bare_title(title):
    """An ad page's title without the body type willhaben puts behind it ('… Sportwagen / Coupé')."""
    return re.sub(r"\s+(?:Cabrio / Roadster|Sportwagen / Coupé|Klein-/ ?Kompaktwagen|Limousine|SUV / Geländewagen|"
                  r"Kombi / Family Van|Kleinbus(?: / \w+)?)$", "", title)


def number(v):
    try:
        x = float(str(v).replace(",", "."))
    except ValueError:
        return None
    return x if math.isfinite(x) and x > 0 else None


def car(at):
    """The car fields of an ad from its attributes ({name: first value}); a search row and the full ad name some of
    them differently. None when it isn't a car ad."""
    if not at.get("CAR_MODEL/MAKE"):
        return None
    yes = lambda k: {"1": True, "Ja": True, "-1": False, "0": False, "Nein": False}.get(at.get(k))  # noqa: E731
    whole = lambda k: int(number(at.get(k)) or 0) or None  # noqa: E731
    return dict(make=at["CAR_MODEL/MAKE"], model=at.get("CAR_MODEL/MODEL") or "", year=whole("YEAR_MODEL"),
                month=whole("YEAR_MODEL_MONTH"), km=whole("MILEAGE"), kw=whole("ENGINE/EFFECT"),
                fuel=at.get("ENGINE/FUEL_RESOLVED") or at.get("ENGINE/FUEL") or None,
                gear=at.get("TRANSMISSION_RESOLVED") or at.get("TRANSMISSION") or None, doors=whole("NO_OF_DOORS"),
                pickerl=yes("CONDITION_REPORT") or False, pickerl_until=month(at.get("CONDITION_REPORT_VALID_UNTIL")),
                owners=whole("NO_OF_OWNERS"), liability=yes("DEFECTS_LIABILITY"), body=body(at.get("CAR_TYPE")),
                spec=at.get("CAR_MODEL/MODEL_SPECIFICATION"), coords=at.get("COORDINATES"))


def body(label):
    """willhaben's body type number for its name on the ad page ('Sportwagen / Coupé' → '9'), None if unknown."""
    return next((n for word, n in BODY_LABEL if word in (label or "").lower()), None)


def month(s):
    """'6.2027', '06/27' → '2027-06'."""
    m = re.fullmatch(r"\s*(\d{1,2})\s*[./]\s*(\d{4}|\d{2})\s*", s or "")
    if not m or not 1 <= int(m.group(1)) <= 12:
        return None
    y = int(m.group(2))
    return "%04d-%02d" % (y + 2000 if y < 100 else y, int(m.group(1)))


# ---- what the text says ----------------------------------------------------------------------------------------

NOT = (r"(?:\b(?:kein\w*|nichts?|ohne|nie|niemals|weder|null|(?<![\d.,])0|frei\s+von)\s+(?:\w+(?:-|\s+(?:und|oder|u\.)|,)?\s+){0,3}|"
       r"\bno\s+)$")
BROKEN = (r"(?:motor\s*|getriebe|turbo|kupplungs)schaden(?!\s+(?:\w+\s+){0,5}(?:behoben|repariert)\b)|motor\s+(?:ist\s+)?"
          r"(?:defekt|kaputt|hin(?!\s+und))\b|getriebe\s+(?:ist\s+)?"
          r"(?:defekt|kaputt)|hagelschaden|totalschaden|nicht\s+fahrbereit|"
          r"nicht\s+fahrtauglich|(?<!heizung )(?<!radio )(?<!navi )(?:springt|startet)\s+(?:derzeit\s+|aktuell\s+|leider\s+)?nicht\b(?!\s+immer)|"
          r"(?:steuer)?kette\s+(?:ist\s+)?(?:übersprungen|gerissen)|(?:zahn)?riemen\s+(?:ist\s+)?gerissen|"
          r"schaden\s+an\s+(?:der\s+(?:steuerkette|kupplung)|dem\s+(?:motor|getriebe))|läuft\s+nur\s+(?:noch\s+)?auf\s+\w+\s+zylinder|"
          r"bastler\w*|teileträger|teileverkauf|ersatzteilspender|ersatzteilträger|zum\s+ausschlachten|zylinderkopfdichtung\s+"
          r"(?:ist\s+)?(?:defekt|kaputt|undicht)")
NO_THANKS = r"\w*\W+(?:\w+\s+){0,3}(?:unerwünscht|zwecklos|nicht|nein|verboten)\b"
EXPORT = (r"nur\s+(?:für\s+|an\s+|im\s+|zum\s+|als\s+)?(?:den\s+)?(?:export|händler|gewerbe\w*|unternehmer)|"
          r"(?<!auch )(?:für|an|zum|in\s+den)\s+(?:den\s+)?(?:händler\s*(?:oder|/|und|u\.)\s*)?export\b(?!" + NO_THANKS + r")|exportfahrzeug|"
          r"\bexport\s*(?:oder|/|und)\s*(?:an\s+)?(?:händler|bastler)(?!" + NO_THANKS + r")|händler\s*(?:/|oder|und)\s*export(?!" + NO_THANKS + r")|"
          r"bevorzugt\s+(?:für\s+|an\s+|in\s+den\s+|zum\s+)?export|\bexport\W{0,2}(?:verkauf\w*|bevorzugt)")
# defects that don't rule a car out but cost money: (technical, looks)
FAULTS = (r"(?<!auftretende )(?<!auftretenden )\b(?:defekt\w*|kaputt\w*|undicht\w*|verstopft|bemängelt)\b|"
          r"getriebe\s+(?:\w+\s+){0,2}(?:ruckelt|rutscht|hakt|springt)\b(?!\s+(?:\w+\s+)?nicht\b)|problem\w*\s+mit\s+(?:dem|der)\s+(?:\w+\s+)?(?:getriebe|motor|"
          r"kupplung|lenkung|elektrik|elektronik|steuerkette|turbo\w*)|getriebetausch|kupplung\s+(?:\w+\s+)?(?:rutscht|schleift)\b(?!\s+(?:\w+\s+)?nicht\b)|"
          r"(?<![\d€] )(?<!euro )(?<!tausch )(?<!preis )(?<!besser )(?:geht|gehen)\s+(?!es\b)(?:\w+\s+)?nicht\b(?!\s+(?:unter|runter|mehr\s+runter|um|auf))|"
          r"(?:braucht|verbraucht)\s+(?:etwas\s+|viel\s+|zu\s+viel\s+)?öl\b|(?:kette|motor|lager|turbo)\s+(?:\w+\s+)?(?:rasselt|klackert|klappert)\b(?!\s+(?:\w+\s+)?nicht\b)|"
          r"(?:abs|esp|airbag|motor|öl)\W?(?:lampe|leuchte|licht)\s+(?:\w+\s+){0,2}(?:leuchtet|brennt|an)\b(?!\s+(?:\w+\s+)?nicht\b)|"
          r"notlauf(?!eigen|reifen)\w*|notprogramm|fehlercode\w*|"
          r"(?:motor)?kontroll?l?(?:euchte|ampe)\s+(?:\w+\s+){0,3}(?:leuchtet|brennt|geht|an)\b(?!\s+(?:\w+\s+)?nicht\b)|"
          r"(?:leuchtet|brennt)\s+(?:\w+\s+){0,2}(?:motor)?(?:kontroll?l?(?:euchte|ampe)|lampe)|"
          r"ölverlust|verliert\s+(?:\w+\s+)?(?:öl|kühl\w*)|(?:hoh\w+|erhöht\w*|typisch\w*)\s+ölverbrauch|"
          r"funktionier(?:t|en)\s+(?:\w+\s+)?nicht\b|"
          r"(?:gehört|gehören|müss\w*|muss|sollte\w*)\s+(?:\w+\s+){0,4}(?:getauscht|erneuert|gemacht|repariert|gerichtet|"
          r"geschweißt|gewechselt|ersetzt|nachgefüllt|überprüft)\b",
          r"\brost(?!frei|arm|schutz|vorsorge|umwandler)\w*|durchrostung\w*|\bdellen?\b|parkschaden|lackschäden|lackschaden")
TITLE_EXPORT = r"\bexport\b|\bnur\s+händler\b"
CRASHED = (r"unfall(?:wagen|auto|fahrzeug|schaden)|(?<!notruf )(?<!hilfe )(?:durch|nach|bei|aufgrund)\s+(?:eine[nms]\s+)?(?:\w+\s+)?(?:auffahr)?unfalls?\b|"
           r"(?:hatte|gab)\s+(?:(?!kein|nie)\w+\s+){0,3}(?:unfall|parkschaden|blechschaden|auffahrunfall)|nicht\s+unfallfrei|"
           r"(?:reparierter?|behobener?|kleiner?|leichter?)\s+unfall\w*")
WRECK = r"durch\s+(?:einen\s+)?unfall\s+(?:\w+\s+)?beschädigt|unfallwagen|unfallauto|unfallfahrzeug"
FREE = r"\bunfallfrei\w*|\b(?:kein\w*|ohne|nie)\s+(?:\w+\s+){0,2}unf[aä]ll\w*"
DONE = (r"(?:neu\w*|erneuert|gewechselt|getauscht|ausgetauscht|gemacht|ersetzt|wurde\s+bei|wechsel\s+(?:wurde\s+)?"
        r"(?:bei|erledigt|durchgeführt|gemacht)|inkl|inklusive|frisch\w*)")
DUE = (r"(?:\bfällig|muss|müss\w*|sollte\w*|gehört|steht\s+an|nicht\s+(?:\w+\s+){0,2}(?:gewechselt|getauscht|gemacht|erneuert)|"
       r"noch\s+nicht|nötig|notwendig|empfohlen)")


def found(rx, t, reject=NOT):
    """The first match of rx in t that isn't negated ("kein Motorschaden"), or None."""
    for m in re.finditer(rx, t):
        if not re.search(reject, t[max(0, m.start() - 45):m.start()]):
            return m
    return None


def clause(t, m, before=60, after=60):
    """The part of the sentence around a match: 'Zahnriemen neu' says nothing about 'Kupplung muss gemacht werden' in
    the next one."""
    left = re.split(r"[\n!;•*]|[.](?!\d)|,(?!\s*(?:wasserpumpe|kupplung|öl))", t[max(0, m.start() - before):m.start()])[-1]
    right = re.sub(r"(?<=\d)[.]\s(?=\d{3})", ".", t[m.end():m.end() + after])   # '225. 800 km'
    right = re.split(r"[\n!;•*]|(?<!\bca)(?<!\bbzw)(?<!\binkl)[.](?=\s|$)", right)[0]
    return left, right


def belt(t):
    """'belt done', 'belt due', 'chain done' … from what the ad says about Zahnriemen or Steuerkette, else None."""
    for word, name in ((r"zahnriemen\w*(?:\s*(?:und|/|\+|&|,|inkl\.?|mit)\s*wasserpumpe)?", "belt"),
                       (r"steuerkette\w*|\bdie\s+kette\b", "chain")):
        said = set()
        for m in re.finditer(word, t):
            left, right = clause(t, m)
            around = re.sub(r"\b(?:kein\w*|nicht)\s+(?:\w+\s+)?(?:notwendig|nötig|fällig|erforderlich)|"
                            r"\b(?:muss|müssen)\s+(?:\w+\s+)?nicht\s+(?:\w+\s+)?(?:gewechselt|getauscht|erneuert|gemacht)|"
                            r"\bnächste\w*\b.*", "", left + m.group(0) + right)
            if re.search(DUE, around):
                said.add("due")
            elif re.search(DONE, around):
                said.add("done")
        if said:
            return name + (" due" if "due" in said else " done")
    return None


def owners(t):
    if re.search(r"\berstbesitz\w*|\b(?:1\.|erste[rnm]?)\s*(?:besitz\w*|hand)\b|\bkeine\s+vorbesitzer|\b1\s+besitzer\b", t):
        return 1
    m = re.search(r"\b([2-9])\.?\s*(?:hand|besitz(?:er|erin)?)\b", t)
    if m:
        return int(m.group(1))
    m = re.search(r"\b(zweit|dritt|viert)(?:besitz\w*|e[rn]?\s+hand)\b", t)
    if m:
        return {"zweit": 2, "dritt": 3, "viert": 4}[m.group(1)]
    m = re.search(r"\b([1-9])\s*vorbesitzer\b", t)
    return int(m.group(1)) + 1 if m else None


def quotes(rx, t, n=2):
    """Up to n short quotes from the text around rx's matches that aren't negated."""
    out, end = [], -1
    for m in re.finditer(rx, t):
        if m.start() < end or re.search(NOT, t[max(0, m.start() - 45):m.start()]):
            continue
        left, right = clause(t, m, 40, 30)
        end = m.end() + len(right)
        out.append(re.sub(r"\s+", " ", (re.sub(r"^\S*\s", "", left) if len(left) >= 40 else left) + m.group(0)
                          + (right.rsplit(" ", 1)[0] if len(right) >= 30 else right)).strip(" ,:-/"))
        if len(out) == n:
            break
    return out


def text_facts(title, descr):
    """What the free text says: {broken, export, accident, faults, looks, belt, book, owners, pickerl_until, new_pickerl,
    no_pickerl}.
    broken, export and accident hold the words that say so; faults and looks are lists of quotes."""
    t = re.sub(r"[ \t]+", " ", ("%s\n%s" % (title or "", descr or "")).lower().replace("–", "-"))
    low = (title or "").lower()
    said = lambda rx: (lambda m: re.sub(r"\s+", " ", m.group(0)) if m else None)(found(rx, t))  # noqa: E731
    f = dict(broken=said(BROKEN) or said(WRECK), export=said(EXPORT) or ("export" if found(TITLE_EXPORT, low) else None))
    crash = said(CRASHED)
    unsure = re.search(r"nicht\s+unfallfrei|unfallfrei\s*:?\s*nein|unfallfrei\w*\s+(?:\w+\s+){0,2}(?:nicht|unbekannt)\b|"
                       r"(?:keine?\s+(?:garantie|gewähr)|nicht)\s+(?:\w+\s+){0,3}unfallfrei", t)
    no = re.search(r"unfallfrei\s*:?\s*nein", t)
    f["accident"] = crash or (no.group(0) if no else None if unsure else "free" if re.search(FREE, t) else None)
    f["faults"], f["looks"] = (quotes(rx, t) for rx in FAULTS)
    f["belt"] = belt(t)
    book = r"service-?\s?(?:heft|buch)|scheckheft|servicegepflegt|service\s+gepflegt|servicehistorie|servicenachweis"
    missing = (r"(?:kein\w*|ohne)\s+(?:\w+\s+){0,2}(?:service-?\s?(?:heft|buch)|scheckheft)|"
               r"(?:service-?\s?(?:heft|buch)|scheckheft)\s+(?:\w+\s+){0,3}(?:nicht|fehlt)")
    f["book"] = False if re.search(missing, t) else True if re.search(book, t) else None
    f["owners"] = owners(t)
    m = re.search(r"(?:pickerl|§\s?57\s?a?|begutachtung)[^\n]{0,40}?\b(?:bis|gültig|-)\s*(?:(?!ab\b|seit\b)[a-zäöü]+\s+)?(?:0?[1-9]|1[0-2])"
                  r"\s*[./]\s*(?:20)?(?:2[5-9]|3\d)\b", t)
    f["pickerl_until"] = month(re.search(r"\d{1,2}\s*[./]\s*\d{2,4}$", m.group(0)).group(0)) if m else None
    later = r"(?!\s+(?:\w+\s+){0,2}(?:möglich|machbar|machen|fällig|nötig|kein|auf|gegen|kann|muss|um|bei|aufpreis))"
    f["new_pickerl"] = bool(re.search(r"(?:pickerl|§\s?57\s?a?)\s+(?:ist\s+|wurde\s+)?(?:ganz\s+)?(?:neu|frisch)\b" + later + "|"
                                      r"(?:neues|frisches)\s+pickerl\s+(?:\w+\s+)?(?:gemacht|vorhanden|bekommen|erhalten|drauf|dabei)", t))
    f["no_pickerl"] = bool(re.search(r"(?:kein|ohne)\s+(?:gültiges\s+|neues\s+|aktuelles\s+)?pickerl(?!\s*(?:probleme?|mängel))|"
                                     r"pickerl\s+(?:ist\s+)?(?:\w+\s+){0,3}(?:abgelaufen|fehlt)", t))
    # a title is short: "mit Pickerl" or "Pickerl 03/2027" there is the seller's claim that it has one
    m = re.search(r"\bpickerl\W{0,3}(?:(?:bis|gültig|neu)\W{1,2}){0,2}(\d{1,2}\s*[./]\s*(?:20\d\d|\d\d))(?!\d)", low)
    f["pickerl_until"] = f["pickerl_until"] or (month(m.group(1)) if m and "neu" not in m.group(0) else None)
    f["new_pickerl"] = f["new_pickerl"] or bool(re.search(r"\b(?:mit|inkl\.?|neue[sm]|frische[sm])\s+(?:\w+\s+)?pickerl\b" + later, low))
    return f


def junk(title):
    """Why the title alone rules a car out (no buy, and no comparable either), else None."""
    f = text_facts(title, "")
    if f["broken"] or f["export"]:
        return "says '%s'" % (f["broken"] or f["export"])
    if f["accident"] not in (None, "free"):
        return "says '%s'" % f["accident"]
    m = found(r"\bdefekt\w*|\bunfall\b|\bschaden\b|\bschlachtfest\b|\bsuche\b|\bankauf\b", (title or "").lower())
    return "says '%s'" % m.group(0) if m else None


def merge(c, title, descr, today=None):
    """The car with what its text adds: a field the seller filled in wins, the text fills the gaps."""
    f = text_facts(title, descr)
    out = dict(c, **{k: f[k] for k in ("broken", "export", "accident", "faults", "looks", "belt", "book")})
    out["owners"] = c.get("owners") or f["owners"]
    out["pickerl_until"] = c.get("pickerl_until") or (None if f["no_pickerl"] else f["pickerl_until"])
    left = months_left(out["pickerl_until"], today or datetime.date.today())
    out["says_no_pickerl"] = f["no_pickerl"] and not out["pickerl_until"]
    if out["says_no_pickerl"]:
        out["pickerl"] = False
    elif left is not None and left >= 0 or left is None and f["new_pickerl"]:
        out["pickerl"] = True                              # sellers forget to tick the box
    return out


def with_pickerl(c, title, text):
    """The car of a search row; an unticked Pickerl box is overruled when the title or the text says there is one."""
    return dict(c, pickerl=c["pickerl"] or merge(c, title, text)["pickerl"])


# ---- market value ----------------------------------------------------------------------------------------------

def group(c):
    """Cars that can be compared at all: make, model, fuel, body type (when the search was by body type) and 2-3 or
    4-5 doors. None without a clear model."""
    if not (c.get("model") and c.get("fuel") and c.get("kw") and c.get("year") and c.get("km")):
        return None
    if re.match(r"sonstige|andere", c["model"], re.I) or re.match(r"sonstige", c["make"], re.I):
        return None
    return c["make"], c["model"], c["fuel"], c.get("body"), (c.get("doors") or 5) < 4


def usable(a):
    """An ad whose price says what a sound car costs: with a Pickerl, no damage or export ad, a believable price."""
    return bool(group(a["car"]) and a["car"]["pickerl"] and not a.get("junk") and (a.get("price") or 0) >= 300
                and a["car"]["km"] >= 1000)


def slopes(ads):
    """{band: (log price per year, per 10,000 km)} measured within groups of the same car and engine."""
    out = {}
    for band in BANDS:
        cells = collections.defaultdict(list)
        for a in ads:
            c = a["car"]
            if usable(a) and band[0] <= c["year"] < band[1]:
                cells[group(c) + (round(c["kw"] / 5),)].append((c["year"], c["km"] / 1e4, math.log(a["price"])))
        xs = []
        for rows in cells.values():
            if len(rows) >= MIN_COMPS:
                my, mk, mp = (statistics.fmean(col) for col in zip(*rows))
                xs += [(y - my, k - mk, p - mp) for y, k, p in rows if abs(p - mp) < 1.1]
        out[band] = SLOPE
        if len(xs) >= 100:
            yy, yk, kk = sum(x[0] ** 2 for x in xs), sum(x[0] * x[1] for x in xs), sum(x[1] ** 2 for x in xs)
            yp, kp = sum(x[0] * x[2] for x in xs), sum(x[1] * x[2] for x in xs)
            det = yy * kk - yk * yk
            if det > 1e-6 * yy * kk:
                # older is never worth more and more km never add value: keep noise from saying so
                out[band] = (min(max((yp * kk - kp * yk) / det, 0), 0.2), max(min((kp * yy - yp * yk) / det, 0), -0.1))
    return out


def index(ads):
    """{group: [usable ads]}, each car once (dealers list the same one twice)."""
    out, seen = collections.defaultdict(list), set()
    for a in ads:
        if usable(a):
            c = a["car"]
            sig = group(c) + (c["year"], c["km"], c["kw"], a["price"])
            if sig not in seen:
                seen.add(sig)
                out[group(c)].append(a)
    return out


def value(a, idx, slope):
    """The car's market value: value, p25, p75, n, conf, level ('same engine' or 'similar engine') and comps (nearest
    first, each with `adj`, its price moved to this car's year and km). None with fewer than MIN_COMPS cars."""
    c = a["car"]
    if not group(c):
        return None
    per_year, per_km = next(slope[b] for b in BANDS if b[0] <= c["year"] < b[1])
    for off, level in zip(POWER, ("same engine", "similar engine")):
        comps = []
        for x in idx.get(group(c), ()):
            o = x["car"]
            dy, dk = c["year"] - o["year"], (c["km"] - o["km"]) / 1e4
            if (x["id"] == a["id"] or abs(dy) > YEARS or abs(dk) > KM / 1e4 or abs(o["kw"] - c["kw"]) > max(off * c["kw"], 1)
                    or (dy, dk, o["kw"]) == (0, 0, c["kw"])):   # the same car in a second ad
                continue
            comps.append((x["price"] * math.exp(per_year * dy + per_km * dk), math.exp(-abs(dy) / 3 - abs(dk) / 6), x))
        if len(comps) < MIN_COMPS:
            continue
        mid = market.wmedian([(p, w) for p, w, _ in comps])
        comps = [x for x in comps if mid / 3 <= x[0] <= mid * 3]
        if len(comps) < MIN_COMPS:
            continue
        val = market.wmedian([(p, w) for p, w, _ in comps])
        prices = sorted(p for p, _, _ in comps)
        q = statistics.quantiles(prices, n=4) if len(prices) >= 4 else [prices[0], val, prices[-1]]
        spread, n = (q[2] - q[0]) / val, len(prices)
        conf = "high" if n >= 10 and spread <= 0.3 else "medium" if n >= 5 and spread <= 0.5 else "low"
        if level != "same engine" and conf == "high":
            conf = "medium"
        years = [c["year"] - x["car"]["year"] for _, _, x in comps]
        if min(years) > 0 or max(years) < 0:               # only older or only newer cars: the value is an extrapolation
            conf = "low"
        comps.sort(key=lambda x: -x[1])
        return dict(value=round(val, -1), p25=round(q[0], -1), p75=round(q[2], -1), n=n, conf=conf, level=level,
                    comps=[dict(x, adj=round(p, -1)) for p, _, x in comps])
    return None


# ---- the ranking -----------------------------------------------------------------------------------------------

def months_left(until, today):
    """Months from today (a date) until the end of 'YYYY-MM'; None when unknown."""
    if not until:
        return None
    y, m = map(int, until.split("-"))
    return (y - today.year) * 12 + m - today.month


def warnings(c, today):
    """[(what a buyer should know, how much it takes off the score)] from the full ad."""
    out = []
    left = months_left(c.get("pickerl_until"), today)
    if not c.get("pickerl"):
        out.append(("ad says no Pickerl" if c.get("says_no_pickerl") else "Pickerl not ticked", 0.15))
    elif left is not None and left < 0:
        out.append(("Pickerl ran out %s" % c["pickerl_until"], 0.10))
    elif left is not None and left <= 3:
        out.append(("Pickerl only to %s" % c["pickerl_until"], 0.05))
    if c.get("accident") not in (None, "free"):
        out.append(("accident: '%s'" % c["accident"], 0.15))
    out += [("'%s'" % q, 0.07) for q in c.get("faults") or []] + [("'%s'" % q, 0.02) for q in c.get("looks") or []]
    if (c.get("belt") or "").endswith("due"):
        out.append((c["belt"], 0.08))
    if c.get("book") is False:
        out.append(("no service book", 0.03))
    if (c.get("owners") or 0) >= 4:
        out.append(("%d owners" % c["owners"], 0.03))
    return out


def rate(a, est, today):
    """Fill est, value, discount, warn and score: the discount weighed by the value's confidence, minus the warnings."""
    a["est"], a["value"] = est, est and est["value"]
    a["discount"] = round(1 - a["price"] / est["value"], 3) if est else None
    a["warn"] = warnings(a["car"], today)
    a["score"] = (round(a["discount"] * market.CONF_WEIGHT[est["conf"]] - sum(w for _, w in a["warn"]), 3)
                  if est else None)
    return a


def rank(a):
    """Sort key: valued cars by score (low confidence after the others), then the ones far below value (read these first: often damage or a wrong year),
    then cars without a value, cheapest first."""
    odd = (a["discount"] or 0) >= market.TOO_GOOD
    return a["score"] is None, odd, bool(a["est"]) and a["est"]["conf"] == "low", -(a["score"] or 0), a["price"]


def tax(c):
    """The engine-based insurance tax in euros a year, paid yearly, for a car first registered before October 2020
    (kW minus 24: 0.62 a month for the first 66, 0.66 for the next 20, 0.75 above, at least 10 kW). None for newer cars,
    whose tax depends on CO2, and for electric ones, which have their own rule."""
    if not c.get("kw") or not c.get("year") or c.get("fuel") in (None, "Elektro", "Wasserstoff"):
        return None
    if c["year"] > 2020 or (c["year"] == 2020 and (c.get("month") or 12) >= 10):
        return None
    if "Hybrid" in c["fuel"]:
        return None
    k = max(c["kw"] - 24, 10)
    return round(12 * (min(k, 66) * 0.62 + min(max(k - 66, 0), 20) * 0.66 + max(k - 86, 0) * 0.75))
