"""Maths for Jay.

- quick_answer(text): exact answers for calculations, percentages, roots, HCF/LCM,
  averages, primes, and (with sympy) equations, derivatives, integrals, limits.
- looks_like_math(text): true for word problems that should go to the AI in "maths mode".
- fill_calcs(text): replaces [[CALC: expression]] in an AI answer with the exact value,
  so the AI never has to do arithmetic in its head.
"""
import ast
import math
import re
import threading
from fractions import Fraction

try:
    import sympy
    from sympy.parsing.sympy_parser import (
        parse_expr, standard_transformations, implicit_multiplication_application,
        convert_xor)
except Exception:
    sympy = None

MAX_EXPONENT = 1000
MAX_BITS = 20000
SYMPY_TIMEOUT = 8


# ---------------------------------------------------------------
# Safe exact calculator (no eval)
# ---------------------------------------------------------------
def _pow(a, b):
    if isinstance(a, Fraction) and isinstance(b, Fraction) and b.denominator == 1:
        e = int(b)
        if abs(e) > MAX_EXPONENT:
            raise ValueError("exponent too large")
        if a == 0 and e < 0:
            raise ZeroDivisionError
        bits = (abs(a.numerator).bit_length() + a.denominator.bit_length()) * abs(e)
        if bits > MAX_BITS:
            raise ValueError("number too big")
        return a ** e
    try:
        r = float(a) ** float(b)
    except OverflowError:
        raise ValueError("number too big")
    if isinstance(r, complex):
        raise ValueError("not a real number")
    return r


def _sqrt(v):
    if isinstance(v, Fraction) and v >= 0:
        n, d = v.numerator, v.denominator
        rn, rd = math.isqrt(n), math.isqrt(d)
        if rn * rn == n and rd * rd == d:
            return Fraction(rn, rd)
    if float(v) < 0:
        raise ValueError("not a real number")
    return math.sqrt(float(v))


def _call(name, args):
    if name == "factorial":
        v = args[0]
        if not (isinstance(v, Fraction) and v.denominator == 1 and 0 <= v <= 2000):
            raise ValueError("factorial needs a whole number up to 2000")
        return Fraction(math.factorial(int(v)))
    if name == "sqrt":
        return _sqrt(args[0])
    if name == "abs":
        return abs(args[0])
    if name in ("floor", "ceil"):
        return Fraction(getattr(math, name)(float(args[0])))
    if name == "log" and len(args) == 2:
        return math.log(float(args[0]), float(args[1]))
    if len(args) != 1:
        raise ValueError("wrong number of arguments")
    fn = {"sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
          "acos": math.acos, "atan": math.atan, "sinh": math.sinh, "cosh": math.cosh,
          "tanh": math.tanh, "exp": math.exp, "ln": math.log, "log": math.log10}.get(name)
    if fn is None:
        raise ValueError("unknown function")
    return fn(float(args[0]))


def _eval(node, depth=0):
    if depth > 60:
        raise ValueError("too complex")
    if isinstance(node, ast.Expression):
        return _eval(node.body, depth + 1)
    if isinstance(node, ast.Constant):
        v = node.value
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("bad number")
        return Fraction(str(v)) if isinstance(v, float) else Fraction(v)
    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, depth + 1)
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return v
        raise ValueError("bad operator")
    if isinstance(node, ast.BinOp):
        a, b = _eval(node.left, depth + 1), _eval(node.right, depth + 1)
        op = node.op
        if isinstance(op, ast.Add):
            return a + b
        if isinstance(op, ast.Sub):
            return a - b
        if isinstance(op, ast.Mult):
            return a * b
        if isinstance(op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0:
            raise ZeroDivisionError
        if isinstance(op, ast.Div):
            return a / b
        if isinstance(op, ast.FloorDiv):
            return Fraction(math.floor(a / b))
        if isinstance(op, ast.Mod):
            return a % b
        if isinstance(op, ast.Pow):
            return _pow(a, b)
        raise ValueError("bad operator")
    if isinstance(node, ast.Name):
        if node.id == "pi":
            return math.pi
        if node.id == "e":
            return math.e
        raise ValueError("unknown name")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise ValueError("bad call")
        return _call(node.func.id, [_eval(a, depth + 1) for a in node.args])
    raise ValueError("unsupported")


_NAMES_OK = {"sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh",
             "tanh", "exp", "ln", "log", "abs", "factorial", "floor", "ceil", "pi", "e"}


def _preprocess(s):
    s = s.strip().rstrip("?=.! ").strip().lower()
    s = re.sub(r"\bmultiplied\s+by\b|\btimes\b", "*", s)          # 7 times 8
    s = re.sub(r"\bdivided\s+by\b", "/", s)                          # 100 divided by 8
    s = re.sub(r"\bplus\b", "+", s)
    s = re.sub(r"\bminus\b", "-", s)
    for a, b in (("×", "*"), ("÷", "/"), ("−", "-"), ("–", "-"), ("π", "pi"),
                 ("√", "sqrt"), ("^", "**")):
        s = s.replace(a, b)
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)                 # 1,000 -> 1000
    s = re.sub(r"(?<=[\d)])\s*x\s*(?=[\d(])", "*", s)              # 12 x 4
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:°|degrees?)", r"(\1*pi/180)", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:%|percent)(?![a-z])", r"(\1/100)", s)
    s = re.sub(r"sqrt\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", s)
    s = re.sub(r"(\d)\s*(pi\b|\()", r"\1*\2", s)
    s = re.sub(r"\)\s*(\d|\()", r")*\1", s)
    return s


def calc(expr):
    """Evaluate a maths expression exactly. Raises ValueError if it is not safe maths."""
    s = _preprocess(expr)
    if not s or len(s) > 200 or not re.fullmatch(r"[0-9a-z+\-*/%().,\s]+", s):
        raise ValueError("not an expression")
    for word in re.findall(r"[a-z]+", s):
        if word not in _NAMES_OK:
            raise ValueError("unknown word")
    if not re.search(r"\d", s):
        raise ValueError("no numbers")
    try:
        return _eval(ast.parse(s, mode="eval"))
    except (SyntaxError, RecursionError, MemoryError) as e:
        raise ValueError(str(e))
    except ZeroDivisionError:
        raise ValueError("division by zero")


def _is_terminating(den):
    for p in (2, 5):
        while den % p == 0:
            den //= p
    return den == 1


def fmt(v, plain=False):
    """Format a result. plain=True: no thousands separators, no fractions."""
    if isinstance(v, Fraction):
        if v.denominator == 1:
            n = v.numerator
            if len(str(abs(n))) > 40:
                return f"{float(n):.6e}"
            return str(n) if plain or abs(n) < 10000 else f"{n:,}"
        approx = f"{float(v):.10g}"
        if plain or _is_terminating(v.denominator):
            return approx
        return f"{v.numerator}/{v.denominator} ≈ {approx}"
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.10g}"
    return str(v)


# ---------------------------------------------------------------
# Common phrases
# ---------------------------------------------------------------
_FILLER = re.compile(
    r"^\W*(?:jay\W+)?(?:(?:please|pls|abeg)\W+)?(?:(?:can|could|will|would)\s+you\s+"
    r"(?:please\s+)?)?(?:calculate|compute|work\s+out|evaluate|find|"
    r"how\s+much\s+is|how\s+many\s+is|tell\s+me|give\s+me|what\s*(?:'s|is|s)\b|whats)?"
    r"\s*(?:the\s+)?(?:value\s+of\s+)?", re.I)


def _num(s):
    return calc(s)


def _numbers(s):
    parts = [p for p in re.split(r"\s*(?:,|\band\b|&)\s*", s) if p.strip()]
    return [_num(p) for p in parts]


def _int_list(s):
    vals = _numbers(s)
    out = []
    for v in vals:
        if not (isinstance(v, Fraction) and v.denominator == 1 and 0 < v <= 10 ** 12):
            raise ValueError("whole numbers only")
        out.append(int(v))
    return out


def _prime_factors(n):
    f, d = {}, 2
    while d * d <= n:
        while n % d == 0:
            f[d] = f.get(d, 0) + 1
            n //= d
        d += 1 if d == 2 else 2
    if n > 1:
        f[n] = f.get(n, 0) + 1
    return f


def _phrases(rest, low):
    m = re.fullmatch(r"(\d[\d,]*(?:\.\d+)?)\s*(?:%|percent|per\s*cent)\s+of\s+(.+)", low)
    if m:
        if re.search(r"[+\-*/×÷]|\b(?:plus|minus|times|divided|multiplied)\b", m.group(2)):
            return None                        # unclear what the % applies to: let the AI decide
        pct, base = _num(m.group(1)), _num(m.group(2))
        return f"{m.group(1)}% of {m.group(2)} = {fmt(pct / 100 * base)}"
    m = (re.fullmatch(r"(.+?)\s+(?:is|as)\s+what\s+percent(?:age)?\s+of\s+(.+)", low)
         or re.fullmatch(r"what\s+percent(?:age)?\s+is\s+(.+?)\s+of\s+(.+)", low)
         or re.fullmatch(r"percent(?:age)?\s+(?:is\s+)?(.+?)\s+of\s+(.+)", low))
    if m:
        a, b = _num(m.group(1)), _num(m.group(2))
        if b == 0:
            return None
        return f"{m.group(1)} is {fmt(a / b * 100)}% of {m.group(2)}"
    m = re.fullmatch(r"(?:the\s+)?square\s+root\s+of\s+(.+)", low)
    if m:
        return f"√{m.group(1)} = {fmt(_sqrt(_num(m.group(1))))}"
    m = re.fullmatch(r"(?:the\s+)?cube\s+root\s+of\s+(.+)", low)
    if m:
        v = _num(m.group(1))
        r = round(abs(float(v)) ** (1 / 3))
        out = (Fraction(r) if r ** 3 == abs(v) else abs(float(v)) ** (1 / 3))
        if v < 0:
            out = -out
        return f"∛{m.group(1)} = {fmt(out)}"
    m = re.fullmatch(r"(.+?)\s+(squared|cubed)", low)
    if m:
        p = 2 if m.group(2) == "squared" else 3
        return f"{m.group(1)}{'²' if p == 2 else '³'} = {fmt(_pow(_num(m.group(1)), Fraction(p)))}"
    m = re.fullmatch(r"(.+?)\s+to\s+the\s+power(?:\s+of)?\s+(.+)", low)
    if m:
        return f"{m.group(1)}^{m.group(2)} = {fmt(_pow(_num(m.group(1)), _num(m.group(2))))}"
    m = re.fullmatch(r"(?:factorial\s+of\s+)?(\d+)\s*!?", low)
    if m and ("factorial" in low or low.endswith("!")):
        return f"{m.group(1)}! = {fmt(_call('factorial', [Fraction(int(m.group(1)))]))}"
    m = re.fullmatch(r"(?:the\s+)?(average|mean|sum|total|product|median)\s+of\s+(.+)", low)
    if m:
        vals = _numbers(m.group(2))
        kind = m.group(1)
        if kind in ("sum", "total"):
            r = sum(vals, Fraction(0))
        elif kind == "product":
            r = Fraction(1)
            for v in vals:
                r *= v
        elif kind == "median":
            s = sorted(vals)
            n = len(s)
            r = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
        else:
            r = sum(vals, Fraction(0)) / len(vals)
        return f"The {kind} is {fmt(r)}"
    m = re.fullmatch(r"(?:the\s+)?(gcd|hcf|lcm)\s+of\s+(.+)", low)
    if m:
        nums = _int_list(m.group(2))
        if len(nums) < 2:
            return None
        r = nums[0]
        for n in nums[1:]:
            r = math.gcd(r, n) if m.group(1) != "lcm" else r * n // math.gcd(r, n)
        return f"The {m.group(1).upper()} of {', '.join(map(str, nums))} is {r:,}"
    m = re.fullmatch(r"is\s+(\d+)\s+(?:a\s+)?prime(?:\s+number)?", low)
    if m:
        n = int(m.group(1))
        if n > 10 ** 12:
            return None
        f = _prime_factors(n) if n > 1 else {}
        return f"Yes, {n} is prime." if n > 1 and list(f.values()) == [1] else (
            f"No, {n} is not prime. " + _factor_text(n, f) if n > 1 else f"No, {n} is not prime.")
    m = re.fullmatch(r"(?:the\s+)?prime\s+factors?(?:isation|ization)?\s+of\s+(\d+)", low)
    if m:
        n = int(m.group(1))
        if not 1 < n <= 10 ** 12:
            return None
        return _factor_text(n, _prime_factors(n))
    return None


def _factor_text(n, f):
    parts = [f"{p}^{e}" if e > 1 else str(p) for p, e in sorted(f.items())]
    return f"{n:,} = " + " × ".join(parts)


# ---------------------------------------------------------------
# Algebra and calculus (needs sympy)
# ---------------------------------------------------------------
_SYM_FUNCS = {"sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh",
              "exp", "log", "ln", "sqrt", "abs", "factorial"}


def _sym(text):
    t = text.strip().replace("^", "**").replace("×", "*").replace("÷", "/").replace("−", "-")
    t = t.replace("π", "pi")
    if not t or len(t) > 120 or re.search(r"[^0-9A-Za-z+\-*/().,=\s]", t):
        raise ValueError("not safe")
    for word in re.findall(r"[A-Za-z_]+", t):
        if word in _SYM_FUNCS or word in ("pi", "e"):
            continue
        if len(word) <= 3 and word.isalpha() and word.islower():
            continue
        raise ValueError("unsupported word")
    local = {"ln": sympy.log, "log": sympy.log, "e": sympy.E, "pi": sympy.pi,
             "sin": sympy.sin, "cos": sympy.cos, "tan": sympy.tan, "asin": sympy.asin,
             "acos": sympy.acos, "atan": sympy.atan, "sinh": sympy.sinh,
             "cosh": sympy.cosh, "tanh": sympy.tanh, "exp": sympy.exp,
             "sqrt": sympy.sqrt, "abs": sympy.Abs, "factorial": sympy.factorial}
    glob = {"Symbol": sympy.Symbol, "Integer": sympy.Integer, "Float": sympy.Float,
            "Rational": sympy.Rational, "Function": sympy.Function, "__builtins__": {}}
    return parse_expr(
        t, local_dict=local, global_dict=glob, evaluate=True,
        transformations=standard_transformations + (implicit_multiplication_application,
                                                    convert_xor))


def _show(expr):
    s = sympy.sstr(expr).replace("**", "^").replace("I", "i")
    try:
        if expr.is_real and not expr.is_Rational and expr.is_number:
            s += f" ≈ {float(expr):.6g}"
    except Exception:
        pass
    return s


def _main_var(*exprs):
    syms = set()
    for e in exprs:
        syms |= getattr(e, "free_symbols", set())
    if not syms:
        return sympy.Symbol("x")
    x = sympy.Symbol("x")
    return x if x in syms else sorted(syms, key=str)[0]


def _solve(body):
    parts = [p for p in re.split(r"\s*(?:,|;|\band\b)\s*", body) if p.strip()]
    eqs = []
    for p in parts:
        if "=" in p:
            left, right = p.split("=", 1)
            eqs.append(sympy.Eq(_sym(left), _sym(right)))
        else:
            eqs.append(sympy.Eq(_sym(p), 0))
    syms = sorted(set().union(*[e.free_symbols for e in eqs]), key=str)
    if not syms:
        return None
    sols = sympy.solve(eqs, syms, dict=True)
    if not sols:
        return "No solution."
    lines = []
    for sol in sols:
        lines.append(", ".join(f"{k} = {_show(v)}" for k, v in sol.items()))
    return "\n".join(lines) if len(lines) > 1 and len(syms) > 1 else " or ".join(lines)


def _symbolic_inner(t):
    low = t.lower()
    m = (re.fullmatch(r"(?:the\s+)?(?:derivative|differentiation)\s+of\s+(.+)", low)
         or re.fullmatch(r"differentiate\s+(.+)", low) or re.fullmatch(r"d/dx\s+(.+)", low))
    if m:
        e = _sym(m.group(1))
        v = _main_var(e)
        return f"d/d{v} of {m.group(1)} = {_show(sympy.diff(e, v))}"
    m = (re.fullmatch(r"(?:the\s+)?(?:integral|antiderivative)\s+of\s+(.+?)(?:\s+from\s+(.+?)\s+to\s+(.+))?", low)
         or re.fullmatch(r"integrate\s+(.+?)(?:\s+from\s+(.+?)\s+to\s+(.+))?", low))
    if m:
        e = _sym(m.group(1))
        v = _main_var(e)
        if m.group(2):
            lo, hi = _sym(m.group(2)), _sym(m.group(3))
            return f"∫ {m.group(1)} d{v} from {m.group(2)} to {m.group(3)} = {_show(sympy.integrate(e, (v, lo, hi)))}"
        return f"∫ {m.group(1)} d{v} = {_show(sympy.integrate(e, v))} + C"
    m = re.fullmatch(r"(?:the\s+)?limit(?:\s+of)?\s+(.+?)\s+as\s+([a-z])\s*(?:->|→|approaches|tends\s+to|goes\s+to)\s*(.+)", low)
    if m:
        e, v, to = _sym(m.group(1)), sympy.Symbol(m.group(2)), _sym(m.group(3))
        return f"limit of {m.group(1)} as {m.group(2)} → {m.group(3)} = {_show(sympy.limit(e, v, to))}"
    m = re.fullmatch(r"(factori[sz]e|factor|expand|simplify)\s+(.+)", low)
    if m:
        e = _sym(m.group(2))
        fn = {"expand": sympy.expand, "simplify": sympy.simplify}.get(m.group(1), sympy.factor)
        return f"{m.group(2)} = {_show(fn(e))}"
    m = re.fullmatch(r"(?:solve|find\s+x|find\s+the\s+roots\s+of|roots\s+of)\s*(?:for\s+[a-z]\s*:?\s*)?(.+)", low)
    if m:
        return _solve(m.group(1))
    if "=" in low and re.search(r"[a-z]", low) and not re.search(r"[a-z]{4,}", low):
        return _solve(low)
    return None


def _symbolic(t):
    if sympy is None:
        return None
    out = {}

    def work():
        try:
            out["v"] = _symbolic_inner(t)
        except Exception:
            out["v"] = None

    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(SYMPY_TIMEOUT)
    if th.is_alive():
        return "That one is too heavy for me to work out quickly."
    return out.get("v")


# ---------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------
def quick_answer(text):
    """Return an exact answer string if this message is a clear maths request, else None."""
    t = " ".join((text or "").split())
    if not t or len(t) > 220:
        return None
    tl = t.lower().strip()
    if tl.strip(" ?.") in ("24/7", "9/11"):
        return None
    fm = re.fullmatch(r"(?:what\s*(?:'s|is|s)\s+)?(\d{1,4})\s*!", tl)     # 7!
    if fm:
        return f"{fm.group(1)}! = {fmt(_call('factorial', [Fraction(int(fm.group(1)))]))}"
    stripped = re.sub(r"^\W*(?:jay\W+)?(?:(?:please|pls|abeg)\W+)?(?:(?:can|could|will|would)\s+you\s+(?:please\s+)?)?(?:what\s*(?:'s|is|s)\s+)?", "", t, flags=re.I)
    sym = _symbolic(stripped)
    if sym:
        return sym

    rest = _FILLER.sub("", t, count=1).strip().rstrip("?.! ")
    if not rest or re.fullmatch(r"\d+(?:\.\d+)?", rest):
        return None
    if re.fullmatch(r"\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}", rest) or re.fullmatch(r"\d+(?:-\d+){2,}", rest):
        return None                                  # a date or a phone number
    low = rest.lower()
    if re.fullmatch(r"[\d.,]+\s*%", rest):
        return None                                  # just "100%"
    try:
        phrase = _phrases(rest, low)
        if phrase:
            return phrase
        value = calc(rest)
        if not re.search(r"[-+*/^x×÷%(]|plus|minus|times|divided|multiplied|sqrt|sin|cos|tan|log|ln|exp|factorial|pi", low):
            return None
        shown = re.sub(r"\s+", " ", rest)
        return f"{shown} = {fmt(value)}"
    except ValueError:
        return None


_MATH_WORDS = re.compile(
    r"\b(solve|calculate|compute|equation|percent(?:age)?|average|mean|median|mode|"
    r"sum of|product of|difference between|ratio|fraction|decimal|simplify|factori[sz]e|"
    r"expand|derivative|integral|integrate|limit|probability|area|perimeter|volume|"
    r"circumference|radius|diameter|hypotenuse|angle|triangle|circle|rectangle|speed|"
    r"distance|interest|profit|loss|discount|tax|sqrt|square root|cube root|power of|"
    r"squared|cubed|algebra|geometry|trigonometry|sine|cosine|tangent|logarithm|log|"
    r"factorial|hcf|lcm|gcd|prime|quadratic|simultaneous|matrix|determinant|"
    r"standard deviation|variance|bodmas|pemdas|bearing|gradient|inequality)\b", re.I)
_GENERIC = re.compile(r"\b(how many|how much|total|each|per|altogether)\b", re.I)


def looks_like_math(text):
    t = text or ""
    if re.search(r"\b(solve|derivative|integral|integrate|simplify|factori[sz]e|quadratic|simultaneous)\b", t, re.I):
        return True
    if re.search(r"\d\s*%\s+(?:of|off)\b", t, re.I):
        return True
    if re.search(r"\d\s*(?:[+*×÷^]|\b(?:plus|minus|times|divided\s+by|multiplied\s+by)\b)\s*\d", t, re.I):
        return True
    numbers = len(re.findall(r"\d+(?:\.\d+)?", t))
    if numbers >= 1 and _MATH_WORDS.search(t):
        return True
    return numbers >= 2 and bool(_GENERIC.search(t))


MATH_PROMPT = (
    " MATH MODE: the person asked a maths question. Work it out carefully, step by "
    "step, but keep the working short: a few plain lines, no tables, no markdown. For "
    "ANY arithmetic, never calculate in your head. Write [[CALC: expression]] and the "
    "system replaces it with the exact value (use * / ** and brackets, ln() for natural "
    "log, log() for base 10). Check that you set the problem up correctly. Finish with "
    "one line that starts with 'Answer:'. The usual three-sentence limit does not apply "
    "to this answer.")

_CALC_RE = re.compile(r"\[\[CALC:\s*(.+?)\s*\]\]", re.S)


def fill_calcs(text):
    def sub(m):
        try:
            return fmt(calc(m.group(1)), plain=True)
        except Exception:
            return m.group(1)
    return _CALC_RE.sub(sub, text)
