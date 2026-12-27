"""Column fit (rule set column_fit_v1): does a verified quote answer its column?

Verification proves a quote is word for word in the paper; it does not prove
the quote belongs in that column ("Results in Table 4 reveal three key
findings." verified as a Metrics cell). For columns with reliable cue words,
the value or its quote must contain one. Open-ended columns (objective,
method, features, problem statement, research gap) are not checked: there is
no cue list that would not also reject good answers. No model call, so saved
answers can be re-verified under this rule.
"""
from __future__ import annotations

import re

_NUMBER = r"\d+(?:\.\d+)?\s?%?"
_CUES = {
    # A named measure, not just a pointer to where results are.
    "metrics": r"accura|precision|recall|\bf1\b|f-?score|f-measure|\bauc\b|\broc\b|\bbleu\b|rouge|meteor|"
               r"bertscore|perplexity|\bem\b|exact match|\bmrr\b|\bndcg|\bmap\b|hit(?:s)?@|recall@|precision@|"
               r"correlat|kendall|spearman|pearson|\btau\b|error|\bmse\b|\bmae\b|\brmse\b|loss|latency|"
               r"throughput|runtime|cost|metric|measure|score|rate\b|ratio|faithfulness|relevanc|fidelity|"
               r"agreement|kappa|win rate|human (?:judg|evaluat|rating)|likert|dice|\biou\b",
    "datasets": r"dataset|data set|benchmark|corpus|corpora|collection|\bdata\b|annotat|questions\b|"
                r"\b[A-Z][A-Za-z]*[A-Z][A-Za-z0-9-]*\b",          # names such as TriviaQA, HotpotQA, MS-MARCO
    "results": rf"{_NUMBER}|outperform|improv|better|worse|higher|lower|increase|decrease|reduc|achiev|"
               r"surpass|exceed|correlat|significant|comparable|competitive|gain|drop|best|state-of-the-art|"
               r"\bsota\b|consistent",
    "key_findings": rf"{_NUMBER}|outperform|improv|better|worse|higher|lower|increase|decrease|reduc|achiev|"
                    r"correlat|significant|find|found|show|demonstrat|reveal|observ|suggest|indicat|"
                    r"conclude|effective|robust|consistent",
    "limitations": r"limit|however|only\b|cannot|can not|can't|does not|do not|did not|unable|fail|"
                   r"unsuit|unsuited|need(?:s|ed)? to|lack|"
                   r"drawback|weakness|shortcoming|challeng|restrict|assum|requir|depend|costly|expensive|"
                   r"bias|not (?:yet|always|suitable|applicable|evaluated|explored)|leave|future|caveat",
    "future_scope": r"future|plan to|we will|will be|extend|extension|further|next step|open (?:question|problem)|"
                    r"direction|remain|leave .{0,40}for|could be|would be interesting|worth",
}
_PATTERNS = {field: re.compile(cue, re.IGNORECASE if field != "datasets" else 0) for field, cue in _CUES.items()}
_DATASET_WORDS = re.compile(_CUES["datasets"].rsplit("|", 1)[0], re.IGNORECASE)

CHECKED_FIELDS = tuple(_CUES)


def fits_column(field: str, text: str) -> bool:
    """True if the text has a cue for the column, or the column is not checked."""
    if field not in _PATTERNS:
        return True
    if field == "datasets":    # lowercase words case-insensitively, dataset names by their capitals
        return bool(_DATASET_WORDS.search(text) or _PATTERNS["datasets"].search(text))
    return bool(_PATTERNS[field].search(text))
