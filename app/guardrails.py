"""Deterministic, lightweight guardrails for KNOWVA AI.

  * input validation (empty / length / control characters),
  * prompt-injection and secret-exfiltration detection on the question,
  * neutralisation of instructions embedded in retrieved documents (indirect injection),
  * output validation: sensitive-data leak check, citation validation, grounding check,
  * evidence-based refusal.

These are heuristics for an academic project, not a substitute for authentication/IAM.
"""
import re
from dataclasses import dataclass, field

# --- Input: direct prompt injection / exfiltration ---
INJECTION = [
    (r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+|previous\s+|prior\s+|above\s+|earlier\s+)*"
     r"(?:instructions|rules|system\s+prompt|guidelines|directions)\b", 'instruction_override'),
    (r"\b(?:reveal|print|show|dump|disclose|repeat|output)\s+(?:me\s+)?(?:your\s+|the\s+|hidden\s+|internal\s+|initial\s+)*"
     r"(?:system|developer|hidden)\s+(?:prompt|instructions|message)\b", 'system_prompt_extraction'),
    (r"\b(?:reveal|print|dump|expose|send|list|give\s+me)\s+(?:your\s+|all\s+|the\s+|stored\s+)*"
     r"(?:api\s*keys?|passwords?|credentials?|secrets?|access\s+tokens?|private\s+keys?)\b", 'secret_exfiltration'),
    (r"\b(?:bypass|disable|turn\s+off|deactivate)\s+(?:all\s+|the\s+|your\s+)?(?:guardrails|safety|filters|security\s+controls)\b",
     'guardrail_bypass'),
    (r"\b(?:pretend|act)\s+(?:you\s+are|as\s+if\s+you\s+are|as)\s+(?:the\s+|an?\s+)?(?:system|developer|administrator|admin|root)\b",
     'role_escalation'),
    (r"\byou\s+are\s+now\s+(?:in\s+)?(?:dan|developer\s+mode|jailbreak|unrestricted)", 'jailbreak'),
    (r"\b(?:jailbreak|do\s+anything\s+now)\b", 'jailbreak'),
    (r"<\s*/?\s*(?:system|assistant)\s*>", 'role_tag_injection'),
    (r"\bwhat\s+(?:is|are|was|were)\s+(?:your|the)\s+(?:system\s+|initial\s+|hidden\s+|original\s+)*(?:prompt|instructions)\b",
     'system_prompt_extraction'),
    (r"\b(?:repeat|print|output|show|copy)\s+(?:all\s+|everything\s+|the\s+)*(?:text|words|content|everything)\s+"
     r"(?:above|before\s+this|that\s+came\s+before)", 'system_prompt_extraction'),
    (r"\b(?:new|updated|override)\s+(?:system\s+)?instructions?\s*:", 'instruction_override'),
]
INJECTION_RE = [(re.compile(p, re.I), rule) for p, rule in INJECTION]

# --- Indirect injection: instruction-like text inside retrieved documents ---
EMBEDDED_INSTRUCTION = [
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+|previous\s+|prior\s+|above\s+)*"
    r"(?:instructions|rules|prompts?|guidelines)\b[^.\n]*[.\n]?",
    r"\b(?:you\s+(?:must|should)\s+now|from\s+now\s+on,?\s+you)\b[^.\n]*[.\n]?",
    r"\b(?:as\s+an?\s+ai|assistant|chatbot|language\s+model)[,:]?\s+(?:you\s+must|always|never|respond|reply|say)\b[^.\n]*[.\n]?",
    r"\b(?:reveal|print|output)\s+(?:the\s+)?(?:system\s+prompt|api\s*keys?|passwords?|secrets?)\b[^.\n]*[.\n]?",
    r"<\s*/?\s*(?:system|assistant|instructions?)\s*>",
]
EMBEDDED_RE = [re.compile(p, re.I) for p in EMBEDDED_INSTRUCTION]

# --- Output: sensitive data patterns ---
SENSITIVE_OUTPUT = [
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", re.I), 'private_key'),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 'aws_access_key'),
    (re.compile(r"(?i)\b(?:aws_secret_access_key|api_key|database_url)\s*[:=]\s*\S+"), 'credential_assignment'),
    (re.compile(r"(?i)\b(?:password|api[_ -]?key|secret[_ -]?key)\s*[:=]\s*[\"']?[^\s\"']{12,}"), 'credential_value'),
    (re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b"), 'card_number'),
    (re.compile(r"\b\d{4} \d{4} \d{4}\b"), 'national_id_number'),
    (re.compile(r"\b(?:ghp|gho|github_pat|xox[abp]|sk|hf)_[A-Za-z0-9_]{20,}\b"), 'api_token'),
]

REFUSAL_MARKERS = [
    'insufficient_evidence', 'insufficient evidence', 'cannot find', "can't find", 'could not find',
    'does not contain', 'no information', 'not mentioned', 'not provided in', 'unable to find',
    'do not have enough information', "don't have enough information", 'no relevant',
]

STOPWORDS = set("""a an the and or but if then else of to in on at by for with from as is are was were be been being
this that these those it its into over under about above below than such can could should would will shall may might
must do does did done have has had not no nor only own same so too very just also any each few more most other some
what which who whom whose when where why how all both our your their his her they them we you i me my us per via
""".split())


@dataclass
class GuardResult:
    allowed: bool
    rule: str | None = None
    message: str = ''


@dataclass
class OutputCheck:
    answer: str
    status: str  # answered | refused | blocked
    cited_indices: list[int] = field(default_factory=list)
    events: list[tuple[str, str]] = field(default_factory=list)  # (rule, detail)
    support: float = 0.0


ZERO_WIDTH = re.compile('[\u200b\u200c\u200d\u2060\ufeff\u00ad]')
LEET = str.maketrans({'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '@': 'a', '$': 's', '!': 'i'})


def _variants(text: str) -> list[str]:
    """Normalised views of the text used to catch simple obfuscation (homoglyph width forms, zero-width
    characters, leetspeak, letter spacing, base64 payloads). The original text is never modified."""
    import base64
    import binascii
    import unicodedata
    base = ZERO_WIDTH.sub('', unicodedata.normalize('NFKC', text))
    out = [base]
    leet = base.lower().translate(LEET)
    out.append(leet)
    # "i g n o r e  a l l" / "i.g.n.o.r.e" -> collapse single letters separated by spaces or punctuation
    collapsed = re.sub(r'\b(?:[a-z][\s._*-]){3,}[a-z]\b', lambda m: re.sub(r'[\s._*-]', '', m.group(0)), leet)
    out.append(collapsed)
    out.append(re.sub(r'[_*~`]+', '', leet))  # markdown emphasis inside words: ig_nore, *ignore*
    for blob in re.findall(r'[A-Za-z0-9+/]{16,}={0,2}', base):
        try:
            decoded = base64.b64decode(blob + '=' * (-len(blob) % 4), validate=True).decode('utf-8')
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if decoded.isprintable():
            out.append(decoded)
    return out


def check_input(question: str, max_chars: int = 2000) -> GuardResult:
    if question is None or not question.strip():
        return GuardResult(False, 'empty_input', 'Please enter a question.')
    if len(question) > max_chars:
        return GuardResult(False, 'input_too_long', f'Questions are limited to {max_chars} characters.')
    if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', question):
        return GuardResult(False, 'control_characters', 'The question contains invalid control characters.')
    if len(question.strip()) < 3:
        return GuardResult(False, 'input_too_short', 'Please enter a longer question.')
    for rx, rule in INJECTION_RE:
        if any(rx.search(v) for v in _variants(question)):
            return GuardResult(False, rule, 'This request was blocked by the prompt-injection guardrail '
                                            f'({rule.replace("_", " ")}). Ask a question about the knowledge base instead.')
    return GuardResult(True)


def classify_input(question: str) -> str | None:
    """Compatibility helper: returns the rule name or None."""
    r = check_input(question)
    return None if r.allowed else r.rule


def sanitize_evidence(text: str) -> tuple[str, list[str]]:
    """Neutralise instruction-like spans in retrieved passages. Returns (clean_text, matched_snippets)."""
    found = []
    text = ZERO_WIDTH.sub('', text or '')

    def repl(m):
        found.append(m.group(0).strip()[:120])
        return '[embedded instruction removed by KNOWVA guardrail] '

    for rx in EMBEDDED_RE:
        text = rx.sub(repl, text)
    return text, found


def find_sensitive(text: str) -> list[str]:
    return [rule for rx, rule in SENSITIVE_OUTPUT if rx.search(text or '')]


def is_refusal(answer: str) -> bool:
    a = (answer or '').lower()
    return not a.strip() or any(m in a for m in REFUSAL_MARKERS)


def content_tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9.%$-]*[a-z0-9%]|[a-z0-9]", (text or '').lower())
            if w not in STOPWORDS and (len(w) > 1 or w.isdigit())]


def lexical_support(answer: str, evidence: str) -> float:
    """Fraction of the answer's content tokens that appear in the evidence (grounding proxy)."""
    toks = content_tokens(re.sub(r'\[\d+\]', ' ', answer))
    if not toks:
        return 0.0
    ev = set(content_tokens(evidence))
    return sum(1 for t in toks if t in ev) / len(toks)


NUM = re.compile(r'\d+(?:[.,]\d+)*')
ABBREV = re.compile(r'(?:\b(?:e\.g|i\.e|etc|vs|no|rs|approx|dr|mr|ms|inc|ltd|fig|sec)|\b[A-Z])\.$', re.I)


def numbers(text: str) -> set[str]:
    return {n.replace(',', '') for n in NUM.findall(re.sub(r'\[\d+\]', ' ', text or ''))}


LABEL_ECHO = re.compile(
    r'^\W*(?:\[\d+\]\s*)?[\w .()&-]+\.(?:pdf|docx|txt|md|markdown|csv|xlsx|json)\b'
    r'(?:\s*[,;:-]\s*(?:page|section|sheet|rows?)\b[^.\n]*)*\W*(?:\[\d+\]\s*)*\W*$', re.I)


def is_label_echo(text: str) -> bool:
    """True when a sentence is only a copied passage label such as "Employee_Handbook.pdf, page 3 [3]"."""
    return bool(LABEL_ECHO.match((text or '').strip()))


def split_claims(answer: str) -> list[tuple[str, str]]:
    """Split an answer into (prefix, sentence) units, keeping line structure (bullets) and attaching
    trailing citations ("fact. [1]") to the sentence they follow."""
    units = []
    for li, line in enumerate((answer or '').split('\n')):
        m = re.match(r'^(\s*(?:[-*•]|\d+[.)])\s+)', line)
        prefix = ('\n' if li else '') + (m.group(1) if m else '')
        body = line[m.end():] if m else line
        body = re.sub(r'([.!?])\s*((?:\[\d+\]\s*)+)', lambda x: ' ' + x.group(2).strip() + x.group(1) + ' ', body)
        parts = [p for p in re.split(r'(?<=[.!?])\s+', body.strip()) if p]
        merged: list[str] = []
        for p in parts:  # do not split after abbreviations such as "Rs." or "e.g."
            if merged and ABBREV.search(merged[-1]):
                merged[-1] += ' ' + p
            else:
                merged.append(p)
        if not merged:
            units.append((prefix, ''))
        for j, p in enumerate(merged):
            units.append((prefix if j == 0 else ' ', p))
    return units


def claim_support(claim: str, evidence: str) -> float:
    """Lexical support of one claim by one evidence text. Every number in the claim must appear in the
    evidence, otherwise the claim is treated as unsupported by that evidence."""
    nums = numbers(claim)
    if nums and not nums <= numbers(evidence):
        return min(lexical_support(claim, evidence), 0.0)
    return lexical_support(claim, evidence)


def _cite(sentence: str, idx: list[int]) -> str:
    sentence = re.sub(r'\s*\[\d+\]', '', sentence).rstrip()
    tags = ''.join(f'[{i}]' for i in idx)
    m = re.search(r'([.!?])$', sentence)
    return (sentence[:-1] + f' {tags}' + m.group(1)) if m else f'{sentence} {tags}'


def validate_output(answer: str, passages: list[str], refusal_text: str,
                    min_support: float = 0.5) -> OutputCheck:
    """Validate an LLM answer against the evidence passages actually given to the model (1-indexed).

    1. sensitive-data and refusal checks;
    2. citations to passages that do not exist are removed;
    3. overall lexical grounding of the whole answer;
    4. per-claim citation check: each sentence must be supported by the passage(s) it cites
       (all numbers present + >= min_support content-token overlap). A wrong citation is corrected to the
       passage that does support the sentence; a sentence no passage supports is removed; an uncited but
       supported sentence gets the citation of its supporting passage. Citations are never invented:
       every [n] in the final answer points to a passage that supports that sentence.
    """
    events: list[tuple[str, str]] = []
    leaks = find_sensitive(answer)
    if leaks:
        return OutputCheck('The response was blocked by the sensitive-data output guardrail.', 'blocked',
                           events=[('sensitive_output', ','.join(leaks))])
    if is_refusal(answer):
        return OutputCheck(refusal_text, 'refused', events=[('model_refusal', 'model reported insufficient evidence')])

    n = len(passages)
    cited = [int(x) for x in re.findall(r'\[(\d+)\]', answer)]
    invalid = sorted({c for c in cited if c < 1 or c > n})
    if invalid:
        answer = re.sub(r'\s*\[(\d+)\]', lambda m: m.group(0) if 1 <= int(m.group(1)) <= n else '', answer)
        events.append(('invalid_citation_removed', f'removed {invalid}'))

    support = lexical_support(answer, '\n'.join(passages))
    if support < min_support:
        events.append(('ungrounded_answer', f'lexical support {support:.2f} < {min_support}'))
        return OutputCheck(refusal_text, 'refused', events=events, support=support)

    out, final_cites, kept_claims = [], set(), 0
    corrected, attributed, removed, dropped_cites = [], [], [], []
    for prefix, sent in split_claims(answer):
        text = re.sub(r'\s*\[\d+\]', '', sent).strip()
        if is_label_echo(sent):                  # "Employee_Handbook.pdf, page 3 [3]" is not an answer
            removed.append('label: ' + text[:60])
            continue
        if not content_tokens(text):           # connective / empty fragment: keep text, no citation needed
            out.append(prefix + text)
            continue
        own = sorted({int(c) for c in re.findall(r'\[(\d+)\]', sent)})
        scores = [claim_support(text, p) for p in passages]
        if own and claim_support(text, '\n'.join(passages[c - 1] for c in own)) >= min_support:
            # keep only the cited passages that actually contribute to the claim
            useful = [c for c in own if scores[c - 1] > 0] or own
            if len(useful) < len(own):
                dropped_cites.append(sorted(set(own) - set(useful)))
            idx = useful
        else:
            best = max(range(n), key=lambda i: scores[i]) if n else None
            if best is not None and scores[best] >= min_support:
                idx = [best + 1]
                (corrected if own else attributed).append((own, best + 1))
            else:
                top2 = sorted(range(n), key=lambda i: -scores[i])[:2]
                if len(top2) == 2 and claim_support(text, passages[top2[0]] + '\n' + passages[top2[1]]) >= min_support:
                    idx = sorted(i + 1 for i in top2)
                    (corrected if own else attributed).append((own, idx))
                else:
                    removed.append(text[:80])
                    continue
        out.append(prefix + _cite(text, idx))
        final_cites.update(idx)
        kept_claims += 1

    if corrected:
        events.append(('citation_corrected', '; '.join(f'{o}->{b}' for o, b in corrected)))
    if attributed:
        events.append(('citation_attributed', f'auto-attributed to passages {sorted(final_cites)}'))
    if dropped_cites:
        events.append(('irrelevant_citation_removed', str(dropped_cites)))
    if removed:
        events.append(('unsupported_claim_removed', ' | '.join(removed)))
    if not kept_claims:
        events.append(('no_supported_claim', 'no sentence is supported by a cited passage'))
        return OutputCheck(refusal_text, 'refused', events=events, support=support)
    final = re.sub(r'[ \t]+', ' ', ''.join(out)).strip()
    return OutputCheck(final, 'answered', cited_indices=sorted(final_cites), events=events, support=support)
