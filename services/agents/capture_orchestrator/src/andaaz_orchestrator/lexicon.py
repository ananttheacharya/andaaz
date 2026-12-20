"""Multilingual kitchen lexicon shared by the extractor, timeline merge, checks and verifier.

Everything here is deterministic: stopwords that must never match an ingredient, cut/coarseness
modifiers, heat words, technique stems, done-when cues, vague-amount classes, and the key/slug
helpers that keep every graph id inside ``^[a-z0-9_]{1,64}$``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache
from typing import Any, Literal

KEY_RE = re.compile(r"^[a-z0-9_]{1,64}$")
_SLUG_STRIP = re.compile(r"[^a-z0-9]+")
_CLAUSE_PUNCT = frozenset(",.;:!?।|")

VagueKind = Literal["to_taste", "small", "arbitrary"]

# ───────────────────────────── ids ─────────────────────────────


def slugify(text: str | None, *, fallback: str = "item", max_len: int = 64) -> str:
    """ASCII key matching ``^[a-z0-9_]{1,64}$`` (non-Latin text falls back to ``fallback``)."""
    raw = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    slug = _SLUG_STRIP.sub("_", raw.lower()).strip("_")
    if not slug:
        slug = _SLUG_STRIP.sub("_", fallback.lower()).strip("_") or "item"
    return slug[:max_len].strip("_") or "item"


def unique_key(base: str, used: set[str], *, max_len: int = 64) -> str:
    """``base`` (slugified) made unique against ``used``; the result is added to ``used``."""
    key = slugify(base, max_len=max_len)
    candidate = key
    n = 2
    while candidate in used:
        suffix = f"_{n}"
        candidate = f"{key[: max_len - len(suffix)].rstrip('_')}{suffix}"
        n += 1
    used.add(candidate)
    return candidate


def is_key(value: Any) -> bool:
    return isinstance(value, str) and bool(KEY_RE.match(value))


# ───────────────────────────── tokens ─────────────────────────────


def _is_edge_junk(ch: str) -> bool:
    # Punctuation, symbols, separators and controls only. Indic vowel signs (matras) are combining
    # marks that ``\W`` would wrongly strip ("पानी" must not become "पान").
    return unicodedata.category(ch)[0] in "PSZC" or ch == "_"


def clean_token(word: str) -> str:
    """Lower-cased word without edge punctuation (Indic scripts and their matras preserved)."""
    text = unicodedata.normalize("NFC", word or "").lower()
    start, end = 0, len(text)
    while start < end and _is_edge_junk(text[start]):
        start += 1
    while end > start and _is_edge_junk(text[end - 1]):
        end -= 1
    return text[start:end]


def ends_clause(word: str) -> bool:
    stripped = (word or "").rstrip()
    return bool(stripped) and stripped[-1] in _CLAUSE_PUNCT


def tokenize_text(text: str) -> list[str]:
    return [t for t in (clean_token(w) for w in re.split(r"[\s/]+", text or "")) if t]


def strip_parenthetical(text: str) -> str:
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", " ", text or "").strip()


# ───────────────────────────── stopwords ─────────────────────────────

_HINDI_FUNCTION = """
hai hain ho hota hoti hote tha thi the hua hui hue mein me main mai par pe se ko ka ki ke kya ye yeh yah
yahi wo woh vo voh wahi is isko ise isme isse us usko use usme usse ab aur or ya phir fir tab jab tak bhi
hi to toh na nahi nahin nai mat bas sab sabko kuch kuchh jo jaise aise waise inko unko apna apne apni hum
ham aap tum mera meri mere uska uski uske iska iski iske accha acha achha achhe achche achchhe achchi
theek thik sahi haan ha han ji bilkul matlab lekin magar kyunki isliye yaha yahan waha wahan abhi pehle
pahle baad baadme saath sath liye wala wali wale jaisa jitna utna itna kitna kaise kaisa zyada jyada
kam bahut bohot bhot ekdum sirf keval upar neeche niche andar bahar beech taraf dono sabhi koi kabhi
hamesha shuru last end agar warna varna nahi_to chalo chaliye dekhiye dekho suno samjho bolo shayad
lagbhag kareeb qareeb takriban approx about around roughly almost bhaiya didi beta mummy mumma mummyji
maa mom baar bar dafa dafaa martaba min mins hr hrs sec secs andaaz andaz andaza andaze andaaze aaj kal din raat subah shaam waqt samay time minit minute minutes second seconds sec
"""
_HINDI_VERBS = """
karo karna karke kar kare karte karti karein kijiye kiya kiye karenge karunga karungi karega karegi
daalo daal dalo daalna daalni daalne daalke daalkar daale daalein daaliye daala daali dalna dale dalke
dena de diya dijiye dete deti dekar dekar_ lo le lena lijiye liya liye lete leti lekar rakho rakh rakhna
rakhe rakhiye rakhte raho rahe rahi raha rahna rehna rehne rahiye hona hone hoga hogi hoge jaata jaati
jaate jaaye jaye jao jaa ja jayega jayegi jaana jaane aana aane aaye aa aata aati aate aaya aayi chalao
chala chalate chalana chalaiye chalaate milao mila milana milake milaakar milaiye banao banana bana
banta banti bante banate banayenge banaenge banane banaya pakao paka pakana pakne pakaiye pakate nikal
nikalo nikalna nikaal nikaalo nikaalna dekh dekhna laga lagao lagana lagta lagti lagte lagaiye hilao
ghumao chhodo chhod chhodna chhodiye bhoono bhuno bhoon bhunna bhunte bhuniye ubaal ubaalo ubalne ubal
ubaalna ubaalein ghotte ghoto ghotna ghotiye pees peeso peesna peeske kaat kaato kaatna kaatke chhaan
chhaano chhaan_lo chhan chhanna dhak dhako dhakna dhakke uthao utaro utaar serve paros parosiye
"""
_MARATHI = """
ghya ghe ghala ghalun ghalaycha ghalayche ghalaychi ghatla ghatli ghatle karun kara karayche karaychi
karaycha karaych karave aahe ahe aahet ahet aani ani mag mhanje nantar tyanantar var varun madhe made
la cha chi che chya tar he pan jara bara ata khup kami jast baghun sodun takun taka zala zali zale hoil
hoto hote hotat bhajun bhaja bhajne paratun parta phodni phodnichi dhuwa dhuvun dhuun dhuwun pilo pilun
pila upar_se sagla sagle saglya thev theva thevun kadha kadhun kadhne shijav shijavun
"""
_DRAVIDIAN = """
haaki haku haakbeku haakidre haakbidi maadi maadu maadbeku mele aamele mattu ide illa beku saaku bari
tara podu poda podunga apram appuram vechu vaichu sethu serthu kalandhu kalakku veyyi veyandi vesi
tarvata kalapandi chesi cheyyandi undi ledu idu adu
"""
_ENGLISH = """
the a an of in on at to for with and or then now add adding added put take pour pouring poured mix
mixing stir stirring cook cooking cooked heat heating heated until till it its this that these those is
are was were be been being some little bit more less into onto from over under well very just also so
let lets we you i our your my me us will would can could should shall keep make making made get got
use using used about around when while after before again all both each few many much other such here
there finish finishing serve serving served season seasoning seasoned toss tossing tossed reserve
reserved drizzle boil boiling boiled done ready minute minutes seconds hot cold warm fresh nice good
nicely gently slowly quickly evenly properly enough really okay ok alright yes no not dont don't do does
did doing one two three four five six seven eight nine ten half quarter first second third next last
finally until till salted plus extra some any every per like look looks see show set
but want wants leave left couple really thing things stuff way lot lots kind sort sure thanks thank enjoy
love going gonna wanna gotta guys everyone today video channel subscribe friends hope comforting fragrant
smelling squeeze strain whatever favorite favourite better much enough already actually basically
try tries trying tried thicker thinner than
"""
# Devanagari, as Sarvam/Whisper write Hindi and Marathi speech: function words, cooking verbs, kitchen words.
_DEVANAGARI = """
और या तो भी ही अब फिर पहले बाद में से को का की के ने पर तक जब जैसे ऐसे यह ये वह वो इस इसमें उसमें
इसे उसे इसको हम आप तुम मैं है हैं था थी थे हो होगा होगी हुआ हुई ना नहीं मत बस चलो आज थोड़ा थोड़ी
थोड़े थोडा ज़्यादा ज्यादा कम सा सी से अच्छा अच्छे अच्छी अच्छे से लगभग करीब ऊपर नीचे साथ बिना वाला
वाली वाले जो कि क्या कैसे कितना कितनी एकदम बिल्कुल हाँ हां
डालो डाल डालें डालिए डालना डालने डाला डाली दो दे दीजिए देना दिया लो ले लीजिए लेना लिया रखो रख
रखें रखना रहो रहे रही रहा करो कर करें करना करके करते किया की करिए पकाओ पका पकाना पकने भूनो भून
भूनना भुनें उबालो उबाल उबालें उबलने उबलने उबलना चलाओ चला चलाते चलाना मिलाओ मिला मिलाना मिलाकर
निकालो निकाल निकालना निकालें छानो छान छानना छान लो काटो काट काटना काटके काट के कूट कूटके कुट पीस
पीसो पीसके पीस के घोटो घोटते घोटते घोटे ढको ढक ढकना बनाओ बना बनाते बनाना बनाएं परोसो परोसें सर्व
होने होना जाए जाने जाता जाती आने आए लगे लगने लगाओ लगाना छोड़ो छोड़ दें देखो देख देखना
घ्या घाला घालून करून आणि मग नंतर वर वरून मध्ये टाका टाकून धुवा धुवून भाजून पिळा
गैस गास चूल्हा आंच आँच तेज धीमी धीमे मध्यम गरम ठंडा पतीला पतीले पतीली कड़ाही कढ़ाई तवा कुकर बर्तन
प्लेट थाली कटोरी चम्मच कप गिलास ढक्कन रंग गहरा हल्का भूरा सुनहरा मिनट मिनिट सेकंड बार टुकड़े टुकड़ा
"""
_KITCHEN_NOT_INGREDIENT = """
gas chulha stove burner flame aanch aanch_par tez dheemi dheeme dheema dheere dheere_dheere sim medium high
low lower higher full band chalu garam thanda gunguna kaccha pakka naram sakht pan kadhai kadai karahi patila bhagona
tawa tava cooker kukar bartan plate thali katori chammach chamach chammache spoon cup glass bowl
jar dabba ladle karchi chimta belan chakla mixie grinder mixer lid dhakkan kitchen recipe dish chai
khana khaana nashta tiffin ras leaves leaf seeds seed powder paste flakes juice pieces piece tukde
tukda dana daane dane daana daal_do colour color rang gehra halka bhoora bhura sunehra golden brown
spices spice ingredients ingredient dark light thick thin gaadha patla smooth texture smell khushboo swaad taste mazedaar tasty dal
"""
STOPWORDS: frozenset[str] = frozenset(
    w for block in (_HINDI_FUNCTION, _HINDI_VERBS, _MARATHI, _DRAVIDIAN, _ENGLISH, _KITCHEN_NOT_INGREDIENT, _DEVANAGARI)
    for w in block.split()
)
# Tokens that are fine at the edge of a multi-word ingredient phrase ("urad dal", "chai patti").
FOOD_HEAD_TOKENS: frozenset[str] = frozenset(
    ["dal", "daal", "oil", "tel", "water", "paani", "pani", "powder", "masala", "leaves", "leaf", "seeds", "seed", "patti", "dana", "daane", "dane", "sauce", "paste", "flakes", "juice", "ras", "pepper", "mirch", "mirchi"]
)
# Liquid/base heads that form compounds with a preceding modifier ("pasta water", "truffle oil").
COMPOUND_HEADS: frozenset[str] = frozenset(["oil", "tel", "water", "paani", "pani", "juice", "stock", "broth", "vinegar"])

# ───────────────────────────── verbs ─────────────────────────────

ADD_VERBS: frozenset[str] = frozenset(
    ["daal", "daalo", "dalo", "daalna", "daalni", "daalne", "daalke", "daalkar", "daale", "daalein", "daaliye", "daala", "daali", "dale", "dalna", "add", "adding", "added", "put", "pour", "pouring", "poured", "drizzle", "sprinkle", "top", "garnish", "ghalun", "ghala", "ghal", "ghala", "ghatla", "ghatli", "ghalaycha", "ghalayche", "haaki", "haku", "haakbeku", "haakbidi", "podu", "poda", "podunga", "veyyi", "vesi", "veyandi", "milao", "milaiye", "chhidko", "chhidak", "dalein", "toss"]
)
MEASURE_VERBS: frozenset[str] = frozenset(
    ["nikal", "nikalo", "nikaal", "nikaalo", "nikalna", "lo", "le", "lena", "lijiye", "ghya", "ghe", "take", "measure", "kadha", "kadhun"]
)
AUX_AFTER_VERB: frozenset[str] = frozenset(
    ["do", "dena", "de", "diya", "dijiye", "dete", "deti", "diye", "dein", "ke", "kar", "karke", "kar_ke", "lo", "le", "dalo", "dijie"]
)
CLAUSE_CONJUNCTIONS: frozenset[str] = frozenset(
    ["aur", "phir", "fir", "then", "and", "aani", "ani", "mag", "mathe", "nantar", "tyanantar", "apram", "appuram", "tarvata", "mattu", "ab"]
)
# Coordinating conjunctions: "do elaichi aur do laung daalo" shares one verb across both clauses.
COORDINATORS: frozenset[str] = frozenset(["aur", "and", "aani", "ani", "mattu"])
# English is verb-first ("add a pinch of salt"), so these verbs open a clause instead of closing it.
EN_LEADING_VERBS: frozenset[str] = frozenset(
    ["add", "put", "pour", "drizzle", "sprinkle", "garnish", "toss", "mix", "stir", "top", "heat", "cook", "boil", "fry", "saute", "season", "finish", "reserve", "serve", "slice", "chop", "grate", "crush", "roast", "simmer", "bring", "transfer", "remove"]
)
CLAUSE_CONJUNCTION_PHRASES: tuple[tuple[str, ...], ...] = (
    ("uske", "baad"),
    ("iske", "baad"),
    ("us", "ke", "baad"),
    ("baad", "mein"),
    ("and", "then"),
    ("after", "that"),
    ("tya", "nantar"),
)
DEICTIC_WORDS: frozenset[str] = frozenset(
    ["ye", "yeh", "ise", "isko", "ishe", "this", "these", "that", "those", "ha", "he", "hi", "idu", "idhu", "idi", "itna"]
)
RINSE_WORDS: frozenset[str] = frozenset(
    ["dhuwa", "dhuvun", "dhuun", "dhuwun", "dhona", "dho", "dholo", "dhoke", "dhokar", "wash", "washed", "rinse", "rinsed", "rinsing"]
)
APPROX_WORDS: frozenset[str] = frozenset(
    ["lagbhag", "kareeb", "qareeb", "takriban", "approx", "approximately", "about", "around", "roughly", "almost"]
)
SEASON_WORDS: frozenset[str] = frozenset(["season", "seasoning", "seasoned"])

# ───────────────────────────── vague amounts ─────────────────────────────

_VAGUE_TO_TASTE = (
    "swaad anusaar", "swad anusar", "swaad anusar", "swadanusar", "swaadanusaar", "to taste",
    "as per taste", "chavinusar", "chavinusaar", "chavi nusar", "ruchige takkastu", "thevaikku",
    "suvaikku erpa", "ruchiki saripada", "swad mujab", "swad moto", "jitna chahiye", "स्वादानुसार",
    "चवीनुसार",
)
_VAGUE_SMALL = (
    "thoda sa", "thodi si", "thode se", "thoda saa", "zara sa", "zara si", "jara sa", "thoda", "thodi",
    "thode", "zara", "jara", "swalpa", "konjam", "konchem", "a little", "a little bit", "a bit",
    "little", "halka sa", "thodu", "थोड़ा सा", "थोड़ा", "ज़रा सा", "जरा सा", "थोडं",
)
_VAGUE_ARBITRARY = (
    "andaaz se", "andaaze se", "andaz se", "andaza se", "andajige", "andajane", "andajuga",
    "hisaab se", "hisab se", "eyeball", "as needed", "as required", "some", "jitna zaroori",
    "अंदाज़ से", "अंदाजाने",
)


def _phrase_tuple(phrases: Iterable[str]) -> tuple[tuple[str, ...], ...]:
    out = {tuple(tokenize_text(p)) for p in phrases}
    return tuple(sorted((p for p in out if p), key=len, reverse=True))


_GAP = r"(?:\s+\w+){0,3}"
SERVING_SUGGESTION_RE = re.compile(
    r"\bgo(?:es)?" + _GAP + r"\s+(?:well|good)\s+with\b"
    r"|\bpairs?" + _GAP + r"\s+well\s+with\b"
    r"|\bserved?" + _GAP + r"\s+with\b"
    r"|\benjoy(?:ed)?" + _GAP + r"\s+with\b"
    r"|\btastes?" + _GAP + r"\s+(?:great|good)\s+with\b"
)


VAGUE_PHRASES: dict[VagueKind, tuple[tuple[str, ...], ...]] = {
    "to_taste": _phrase_tuple(_VAGUE_TO_TASTE),
    "small": _phrase_tuple(_VAGUE_SMALL),
    "arbitrary": _phrase_tuple(_VAGUE_ARBITRARY),
}
VAGUE_TOKENS: frozenset[str] = frozenset(t for kind in VAGUE_PHRASES.values() for p in kind for t in p)
# Unit codes that are themselves an "andaaz" (pinch, drizzle): numeric but reported as to_taste.
ANDAAZ_UNITS: frozenset[str] = frozenset({"chutki", "chutki_large", "pinch", "dash", "dhaar", "boond"})


def classify_vague(tokens: list[str]) -> VagueKind | None:
    """The strongest vague class present in ``tokens`` (to_taste > arbitrary > small)."""
    joined = f" {' '.join(tokens)} "
    for kind in ("to_taste", "arbitrary", "small"):
        for phrase in VAGUE_PHRASES[kind]:  # type: ignore[index]
            if f" {' '.join(phrase)} " in joined:
                # "thoda kam"/"thoda zyada" are modifiers of a real amount, not vague amounts.
                if kind == "small" and re.search(r" (?:thoda|thodi|zara) (?:kam|zyada|jyada) ", joined):
                    continue
                return kind  # type: ignore[return-value]
    return None


# ───────────────────────────── prep / cut / coarseness ─────────────────────────────

# phrase -> (field, value); fields: cut, coarseness, note
_PREP_SPECS: tuple[tuple[str, str, str], ...] = (
    ("finely chopped", "cut", "finely_chopped"),
    ("finely chop", "cut", "finely_chopped"),
    ("barik kata", "cut", "finely_chopped"),
    ("bareek kata", "cut", "finely_chopped"),
    ("barik kaat", "cut", "finely_chopped"),
    ("bareek kaat", "cut", "finely_chopped"),
    ("barik chirun", "cut", "finely_chopped"),
    ("minced", "cut", "minced"),
    ("chopped", "cut", "chopped"),
    ("chop", "cut", "chopped"),
    ("kata hua", "cut", "chopped"),
    ("kata", "cut", "chopped"),
    ("kaat ke", "cut", "chopped"),
    ("kaatke", "cut", "chopped"),
    ("kaat kar", "cut", "chopped"),
    ("chirun", "cut", "chopped"),
    ("chirlela", "cut", "chopped"),
    ("diced", "cut", "diced"),
    ("thinly sliced", "cut", "thinly_sliced"),
    ("thinly slice", "cut", "thinly_sliced"),
    ("sliced", "cut", "sliced"),
    ("slice", "cut", "sliced"),
    ("lambi kati", "cut", "sliced"),
    ("grated", "cut", "grated"),
    ("grate", "cut", "grated"),
    ("kaddukas", "cut", "grated"),
    ("kaddu kas", "cut", "grated"),
    ("kaddukash", "cut", "grated"),
    ("kaddu kash", "cut", "grated"),
    ("kisun", "cut", "grated"),
    ("kisleli", "cut", "grated"),
    ("ghisa", "cut", "grated"),
    ("shredded", "cut", "grated"),
    ("kootke", "cut", "crushed"),
    ("kutke", "cut", "crushed"),
    ("kootkar", "cut", "crushed"),
    ("koot ke", "cut", "crushed"),
    ("kut ke", "cut", "crushed"),
    ("kuttun", "cut", "crushed"),
    ("thechun", "cut", "crushed"),
    ("crushed", "cut", "crushed"),
    ("crush", "cut", "crushed"),
    ("pees ke", "cut", "powder"),
    ("peeske", "cut", "powder"),
    ("pisa hua", "cut", "powder"),
    ("pisi", "cut", "powder"),
    ("ground", "cut", "powder"),
    ("powdered", "cut", "powder"),
    ("whole", "cut", "whole"),
    ("sabut", "cut", "whole"),
    ("mota", "coarseness", "coarse"),
    ("moti", "coarseness", "coarse"),
    ("mote", "coarseness", "coarse"),
    ("coarse", "coarseness", "coarse"),
    ("coarsely", "coarseness", "coarse"),
    ("dardara", "coarseness", "coarse"),
    ("jada", "coarseness", "coarse"),
    ("bareek", "coarseness", "fine"),
    ("barik", "coarseness", "fine"),
    ("baarik", "coarseness", "fine"),
    ("fine", "coarseness", "fine"),
    ("mehin", "coarseness", "fine"),
    ("roasted", "note", "roasted"),
    ("bhuna hua", "note", "roasted"),
    ("bhuna", "note", "roasted"),
    ("soaked", "note", "soaked"),
    ("bhigoya", "note", "soaked"),
    ("bhigoya hua", "note", "soaked"),
    ("bhigo ke", "note", "soaked"),
    ("bhijavlele", "note", "soaked"),
    ("melted", "note", "melted"),
    ("pighla", "note", "melted"),
    ("boiled", "note", "boiled"),
    ("ubla hua", "note", "boiled"),
)
PREP_PHRASES: tuple[tuple[tuple[str, ...], str, str], ...] = tuple(
    sorted(((tuple(tokenize_text(p)), f, v) for p, f, v in _PREP_SPECS), key=lambda x: len(x[0]), reverse=True)
)
PREP_TOKENS: frozenset[str] = frozenset(t for p, _, _ in PREP_PHRASES for t in p)

_CUT_CLASS_MAP = {
    "grated_fine": "grated",
    "grated_coarse": "grated",
    "shredded": "grated",
    "chopped_fine": "finely_chopped",
    "fine_chop": "finely_chopped",
    "finely_chopped": "finely_chopped",
    "minced": "minced",
    "diced": "diced",
    "cubed": "diced",
    "chopped": "chopped",
    "sliced": "sliced",
    "thin_sliced": "thinly_sliced",
    "julienne": "sliced",
    "crushed": "crushed",
    "powder": "powder",
    "paste": "paste",
    "whole": "whole",
}


def normalize_cut(value: str | None) -> str | None:
    if not value:
        return None
    key = slugify(value, fallback="")
    if key in _CUT_CLASS_MAP:
        return _CUT_CLASS_MAP[key]
    for stem, mapped in (
        ("grat", "grated"), ("shred", "grated"), ("mince", "minced"), ("dice", "diced"),
        ("slice", "sliced"), ("crush", "crushed"), ("chop", "chopped"), ("powder", "powder"),
        ("paste", "paste"), ("whole", "whole"),
    ):
        if stem in key:
            return "finely_chopped" if mapped == "chopped" and "fine" in key else mapped
    return key or None


_FORM_CUT = (
    ("grated", "grated"), ("shred", "grated"), ("sliced", "sliced"), ("slice", "sliced"),
    ("chopped", "chopped"), ("diced", "diced"), ("crushed", "crushed"), ("minced", "minced"),
    ("powder", "powder"), ("paste", "paste"), ("whole", "whole"),
)


def cut_from_form(form: str | None) -> str | None:
    """Map a visual ``form`` string ("grated", "sliced cloves", "whole") to a cut class."""
    text = (form or "").lower()
    for needle, cut in _FORM_CUT:
        if needle in text:
            if cut == "chopped" and ("fine" in text or "finely" in text):
                return "finely_chopped"
            return cut
    return None


COARSENESS_VALUES = frozenset({"powder", "fine", "medium", "coarse", "whole", "paste", "liquid", "unknown"})


def normalize_coarseness(value: str | None) -> str | None:
    if not value:
        return None
    v = str(value).strip().lower()
    if v in COARSENESS_VALUES:
        return v
    if v in ("mota", "moti", "dardara", "thick"):
        return "coarse"
    if v in ("bareek", "barik", "thin", "superfine", "very_fine"):
        return "fine"
    return None


# ───────────────────────────── heat ─────────────────────────────

_HEAT_PHRASES: tuple[tuple[str, str], ...] = (
    ("dheemi aanch", "low"), ("dheemi anch", "low"), ("dheeme gas", "low"), ("dheemi gas", "low"),
    ("dheeme dheeme", "low"), ("halki aanch", "low"), ("low flame", "low"), ("low heat", "low"),
    ("sim par", "low"), ("manda achevar", "low"), ("mand aach", "low"), ("dheemi", "low"),
    ("tez aanch", "high"), ("tez gas", "high"), ("full gas", "high"), ("high flame", "high"),
    ("high heat", "high"), ("tez", "high"), ("medium flame", "medium"), ("medium heat", "medium"),
    ("madhyam aanch", "medium"), ("medium", "medium"), ("gas band", "off"), ("gas off", "off"),
    ("band kar", "off"), ("flame off", "off"), ("turn off", "off"),
)
HEAT_PHRASES: tuple[tuple[tuple[str, ...], str], ...] = tuple(
    sorted(((tuple(tokenize_text(p)), h) for p, h in _HEAT_PHRASES), key=lambda x: len(x[0]), reverse=True)
)

# ───────────────────────────── techniques ─────────────────────────────

# spoken stem (token or phrase) -> technique catalog id
_TECHNIQUE_STEMS: tuple[tuple[str, str], ...] = (
    ("ubaal", "ubaalna"), ("ubaalo", "ubaalna"), ("ubal", "ubaalna"), ("ubaalna", "ubaalna"),
    ("boil", "ubaalna"), ("boiling", "ubaalna"), ("ukalne", "ubaalna"),
    ("bhoono", "bhunna"), ("bhuno", "bhunna"), ("bhoon", "bhunna"), ("bhunna", "bhunna"),
    ("bhuniye", "bhunna"), ("paratne", "bhunna"),
    ("saute", "saute"), ("sauté", "saute"), ("sauteed", "saute"),
    ("tadka", "tadka"), ("phodni", "tadka"), ("chhaunk", "tadka"), ("tempering", "tadka"),
    ("temper", "tadka"),
    ("kootke", "kootna"), ("kutke", "kootna"), ("kootna", "kootna"), ("crush", "kootna"),
    ("crushed", "kootna"),
    ("kaddukas", "kaddukas"), ("kaddu kas", "kaddukas"), ("grate", "kaddukas"), ("grated", "kaddukas"),
    ("kaat", "kaatna"), ("kaato", "kaatna"), ("kaatna", "kaatna"), ("chop", "kaatna"),
    ("chopped", "kaatna"), ("slice", "kaatna"), ("sliced", "kaatna"), ("chirun", "kaatna"),
    ("pees", "grind_paste"), ("peesna", "grind_paste"), ("grind", "grind_paste"),
    ("chhaan", "chhanna_strain"), ("chhaano", "chhanna_strain"), ("chhanna", "chhanna_strain"),
    ("strain", "chhanna_strain"), ("strained", "chhanna_strain"), ("galne", "chhanna_strain"),
    ("bhigo", "bhigona_soak"), ("bhigona", "bhigona_soak"), ("soak", "bhigona_soak"),
    ("soaked", "bhigona_soak"),
    ("simmer", "simmer"), ("khadkana", "simmer"),
    ("kadhna", "kadhna"), ("gaadha karna", "kadhna"), ("reduce", "kadhna"), ("cooked down", "kadhna"),
    ("ghotte", "mathna_churn"), ("ghotna", "mathna_churn"), ("ghoto", "mathna_churn"),
    ("bhajun", "dry_roast"), ("bhajne", "dry_roast"), ("roast", "dry_roast"),
    ("garnish", "garnish"), ("upar se", "garnish"),
    ("fry", "shallow_fry"), ("talna", "talna"), ("deep fry", "talna"),
    ("seeti", "pressure_cook"), ("pressure cook", "pressure_cook"),
    # db/seeds/techniques.yaml already has goondhna/belna_roll/rest_dough with full synonym lists
    # (catalog ids + hi synonyms quoted below); these stems were just never added here, so
    # resolver.technique(tech) always returned a real record but find_phrases() never found these
    # words in the first place -- confirmed live, 2026-12-20, as the missing knead/rest/roll steps.
    ("gundho", "goondhna"), ("goondhna", "goondhna"), ("goondh", "goondhna"), ("gundhkar", "goondhna"),
    ("aata lagana", "goondhna"), ("knead", "goondhna"), ("kneaded", "goondhna"), ("kneading", "goondhna"),
    ("bel", "belna_roll"), ("belo", "belna_roll"), ("belna", "belna_roll"), ("belkar", "belna_roll"),
    ("roti belna", "belna_roll"), ("roll out", "belna_roll"), ("rolled out", "belna_roll"),
    ("rolling out", "belna_roll"), ("roll chapati", "belna_roll"), ("roll flatbread", "belna_roll"),
    # Bare "rakho"/"rakhna" is the generic Hindi "keep" verb (see _HINDI_VERBS, line ~101) and is
    # used for far more than resting dough ("side mein rakho", "dhak ke rakho"), so it is left out
    # here to avoid over-segmenting unrelated instructions into a false "rest" step. Only the
    # unambiguous phrases from the catalog's own synonym list are mapped.
    ("dhak kar rakhna", "rest_dough"), ("dhak kar rakho", "rest_dough"), ("aata set hone dena", "rest_dough"),
    ("rest dough", "rest_dough"), ("let batter rest", "rest_dough"), ("rest the dough", "rest_dough"),
    ("rest", "rest_dough"), ("resting", "rest_dough"), ("rested", "rest_dough"),
)
TECHNIQUE_STEMS: tuple[tuple[tuple[str, ...], str], ...] = tuple(
    sorted(((tuple(tokenize_text(p)), t) for p, t in _TECHNIQUE_STEMS), key=lambda x: len(x[0]), reverse=True)
)

# ───────────────────────────── done-when cues ─────────────────────────────

# phrase -> (channel, canonical cue)
_DONE_CUES: tuple[tuple[str, str, str], ...] = (
    ("ubaal aane", "visual", "rolling boil"), ("ubaal aa", "visual", "rolling boil"),
    ("ubal aane", "visual", "rolling boil"), ("rolling boil", "visual", "rolling boil"),
    ("rang gehra", "visual", "colour deepens"), ("gehra bhoora", "visual", "deep brown colour"),
    ("gehra rang", "visual", "colour deepens"), ("deep brown", "visual", "deep brown colour"),
    ("darker", "visual", "colour deepens"), ("golden brown", "visual", "golden brown"),
    ("sunehra", "visual", "golden brown"), ("ghee chhod", "visual", "ghee separates at edges"),
    ("tel chhod", "visual", "oil separates at edges"), ("oil separates", "visual", "oil separates at edges"),
    ("ghee separates", "visual", "ghee separates at edges"), ("gaadha", "visual", "mixture thickens"),
    ("gadha", "visual", "mixture thickens"), ("thick", "visual", "mixture thickens"),
    ("thickens", "visual", "mixture thickens"), ("until thick", "visual", "mixture thickens"),
    ("translucent", "visual", "onions turn translucent"), ("naram", "visual", "softened"),
    ("gal jaye", "visual", "softened"), ("seeti", "audio", "pressure cooker whistle"),
    ("tadakne", "audio", "seeds splutter"), ("tadak", "audio", "seeds splutter"),
    ("chatakne", "audio", "seeds splutter"), ("splutter", "audio", "seeds splutter"),
    ("spluttered", "audio", "seeds splutter"), ("tadtadne", "audio", "seeds splutter"),
    ("lumps", "visual", "no lumps"), ("gutliyan", "visual", "no lumps"),
)
DONE_CUES: tuple[tuple[tuple[str, ...], str, str], ...] = tuple(
    sorted(((tuple(tokenize_text(p)), c, v) for p, c, v in _DONE_CUES), key=lambda x: len(x[0]), reverse=True)
)

WARNING_MARKERS: tuple[tuple[str, ...], ...] = _phrase_tuple(
    ("mat daalna", "mat dalna", "mat daalo", "zyada mat", "jyada mat", "dhyaan rakhna", "dhyan rakhna",
     "dhyaan se", "careful", "jal jayega", "jal jaayega", "jalne mat", "burn", "nahi to", "warna",
     "be careful", "don't", "dont", "avoid", "never")
)
TIP_MARKERS: tuple[tuple[str, ...], ...] = _phrase_tuple(
    ("chalate raho", "chalate rahna", "hilate raho", "keep stirring", "dheeme dheeme", "achche se",
     "achhe se", "accha se", "slowly", "tabhi", "tab hi", "secret", "tip", "hamesha", "always",
     "ghotte raho", "upar se")
)


def find_phrases(
    tokens: list[str], phrases: Iterable[tuple[tuple[str, ...], Any]]
) -> list[tuple[int, int, Any]]:
    """Non-overlapping longest-first matches of ``(phrase_tokens, payload)`` in ``tokens``."""
    hits: list[tuple[int, int, Any]] = []
    taken = [False] * len(tokens)
    ordered = sorted(phrases, key=lambda x: len(x[0]), reverse=True)
    for phrase, payload in ordered:
        n = len(phrase)
        if n == 0:
            continue
        for i in range(len(tokens) - n + 1):
            if any(taken[i : i + n]):
                continue
            if tuple(tokens[i : i + n]) == phrase:
                hits.append((i, i + n, payload))
                for k in range(i, i + n):
                    taken[k] = True
    hits.sort(key=lambda h: h[0])
    return hits


def contains_phrase(tokens: list[str], phrases: Iterable[tuple[str, ...]]) -> bool:
    joined = f" {' '.join(tokens)} "
    return any(f" {' '.join(p)} " in joined for p in phrases if p)


# ───────────────────────────── sensitivity & native names ─────────────────────────────

SENSITIVITY_RANK = {"high": 0, "medium": 1, "low": 2}

_SCRIPT_RANGES = {
    "hi": (0x0900, 0x097F),
    "mr": (0x0900, 0x097F),
    "bn": (0x0980, 0x09FF),
    "gu": (0x0A80, 0x0AFF),
    "ta": (0x0B80, 0x0BFF),
    "te": (0x0C00, 0x0C7F),
    "kn": (0x0C80, 0x0CFF),
    "ml": (0x0D00, 0x0D7F),
}


def lang_code(lang: str | None) -> str:
    return re.split(r"[-_]", (lang or "").strip().lower(), maxsplit=1)[0]


def _in_script(text: str, lang: str) -> bool:
    lo, hi = _SCRIPT_RANGES[lang]
    return any(lo <= ord(ch) <= hi for ch in text)


def native_name(record: dict[str, Any] | None, languages: Iterable[str] | None) -> str | None:
    """First native-script synonym of ``record`` for the cook's primary Indic language."""
    if not record:
        return None
    synonyms = record.get("synonyms") or {}
    if not isinstance(synonyms, dict):
        return None
    for lang in (lang_code(lang) for lang in (languages or [])):
        if lang not in _SCRIPT_RANGES:
            continue
        for term in synonyms.get(lang) or []:
            if isinstance(term, str) and _in_script(term, lang):
                return term
    return None


@lru_cache(maxsize=4096)
def is_stopword(token: str) -> bool:
    return token in STOPWORDS or len(token) <= 1 or token.isdigit()


def format_time(t: float | None) -> str:
    if t is None:
        return ""
    total = max(0, int(round(t)))
    return f"{total // 60}:{total % 60:02d}"
