"""Bloom's taxonomy (revised, Anderson & Krathwohl 2001): classifying questions by cognitive level.

    classify(question) -> {"level", "confidence", "cue"}

Each level has its characteristic task verbs and question frames ("Define…", "Explain why…",
"What would happen if…", "Compare…", "Which is the better choice…", "Design…"). A question is
scored against every level and given the highest one it clearly asks for. The verb lists follow the
revised taxonomy's standard verb tables, trimmed to verbs that are unambiguous in quiz questions.

The classifier is used three ways:
- to label questions the offline engine writes;
- to check the level the language model gives its own questions. When the model's label and the
  question's wording disagree by more than one level, the wording wins and the change is counted
  (repairs["bloom_relabelled"]);
- to measure agreement between the model and the taxonomy, for the evaluation.
"""
import re

LEVELS = ["remember", "understand", "apply", "analyze", "evaluate", "create"]
RANK = {lvl: i for i, lvl in enumerate(LEVELS)}
_TASK = r"(?:^|[.:;]\s+|\b(?:would|could|should|can|will) you |\byou (?:need|want) to |\bhow (?:would|could) you |\bask(?:ed)? to )"

CUES = {
    "remember": [r"\bdefine\b", r"\bwhat is (?:a |an |the )?\w+(?: \w+)?\?$", r"\bwhat (?:are|does) .* stand for\b", r"\blist\b",
                 r"\bname\b", r"\brecall\b", r"\bstate\b", r"\bwhich term\b", r"\bfill in the blank\b", r"\bidentify the term\b",
                 r"\bwhat is called\b", r"\bis called\b", r"\btrue or false\b", r"\bwho\b", r"\bwhen did\b"],
    "understand": [r"\bexplain\b", r"\bdescribe\b", r"\bsummari[sz]e\b", r"\bin your own words\b", r"\binterpret\b",
                   r"\bparaphrase\b", r"\bwhy (?:is|are|does|do)\b", r"\bwhat does .* mean\b", r"\bbest describes\b",
                   r"\bclassify\b", r"\bgive an example\b", r"\billustrate\b", r"\bwhat is the purpose\b", r"\bhow does\b"],
    "apply": [r"\bapply\b", r"\buse\b .* to\b", r"\bcalculate\b", r"\bcompute\b", r"\bsolve\b", r"\bdemonstrate\b",
              r"\bwhat would happen\b", r"\bwhat happens if\b", r"\bin this situation\b", r"\bscenario\b", r"\bgiven\b",
              r"\bimplement\b", r"\bconfigure\b", r"\bpredict\b", r"\bwhich concept (?:applies|fits|does this example)\b",
              r"\byou are building\b", r"\bimagine\b"],
    "analyze": [r"\banaly[sz]e\b", r"\bcompare\b", r"\bcontrast\b", r"\bdistinguish\b", r"\bdifferentiate\b",
                r"\bdifference between\b", r"\brelate\b", r"\brelationship\b", r"\bmost directly connected\b",
                r"\bwhy (?:is|might) .* (?:failing|fail|wrong)\b", r"\bidentify (?:why|the cause)\b", r"\bexamine\b",
                r"\bbreak down\b", r"\bwhat (?:causes|caused)\b", r"\bhow are .* related\b"],
    "evaluate": [r"\bevaluate\b", r"\bjudge\b", r"\bjustify\b", r"\bassess\b", r"\bcritique\b", r"\bdefend\b",
                 r"\bwhich (?:is|would be) (?:the )?(?:better|best|more appropriate)\b", r"\bshould you\b",
                 r"\brecommend\b", r"\bargue\b", r"\bweigh\b", r"\bis it (?:better|wise|appropriate)\b",
                 r"\bwhen (?:would|should) you (?:choose|prefer)\b", r"\bpros and cons\b", r"\bstrengths and weaknesses\b",
                 # "Compare X and Y" is analysis; comparing them *for* a purpose is a judgement.
                 r"\bcompare\b.*\b(?:for|in) (?:this|a|an|the|your|our) \w+"],
    # Create verbs count only as the task itself ("Design a…", "How would you design…"), so "for this
    # network design" or "the plan" don't make a question creative.
    "create": [_TASK + r"(?:design|propose|construct|formulate|devise|plan|develop|invent|compose|create|build|write)\b",
               r"\bcome up with\b", r"\bhow would you combine\b"],
}
_COMPILED = {lvl: [re.compile(p, re.I) for p in pats] for lvl, pats in CUES.items()}


def classify(question: str) -> dict:
    """The highest level the question clearly asks for; remember when nothing matches."""
    text = " ".join(question.split())
    found = {lvl: [p.pattern for p in pats if p.search(text)] for lvl, pats in _COMPILED.items()}
    matched = [lvl for lvl in LEVELS if found[lvl]]
    if not matched:
        return {"level": "remember", "confidence": 0.3, "cue": None}
    level = matched[-1]                               # the highest cognitive demand present
    confidence = min(0.95, 0.55 + 0.15 * len(found[level]) + (0.1 if len(matched) == 1 else 0))
    return {"level": level, "confidence": round(confidence, 2), "cue": found[level][0]}


def reconcile(model_level: str, question: str) -> tuple[str, bool]:
    """(level to use, whether it changed). The model's label stands unless the wording clearly asks
    for a level more than one step away."""
    guess = classify(question)
    if model_level not in RANK:
        return guess["level"], True
    if guess["cue"] and guess["confidence"] >= 0.7 and abs(RANK[guess["level"]] - RANK[model_level]) > 1:
        return guess["level"], True
    return model_level, False
