"""Static source checks. Examples are review suggestions and never run on submitted code."""
import ast
import re
from bisect import bisect_right


# Each rule describes the observation, its consequence, and the trade-off of a change.
RULES = {
    "syntax": ("Python syntax error", "high", "Syntax", "Python cannot parse the file.", "Check this line and the previous one, then parse the file again.", "The parser can report the line after the original mistake."),
    "zero": ("Division by a literal zero", "high", "Correctness", "For built-in numeric types this operation raises ZeroDivisionError when reached.", "Check the denominator and define what a zero input should mean.", "The correct fallback depends on the calculation and its callers."),
    "mutable": ("Shared default argument", "medium", "State management", "Python creates this default once. A mutation can carry data from one call into the next.", "Use a None default and initialize the collection inside the function.", "Explicit None will now create a fresh collection. Check callers that pass None deliberately."),
    "bare": ("Unqualified exception handler", "medium", "Exception handling", "This handler also catches interpreter exit and keyboard interrupts, which can prevent a clean shutdown.", "Catch the exceptions this operation can recover from.", "Unexpected exceptions will propagate. Choose types based on the operation."),
    "dynamic": ("Dynamic code execution", "high", "Security review", "This call can execute Python contained in its argument. The risk depends on who controls that input.", "Trace the input to its source. For a data format such as JSON, use the corresponding parser.", "A data parser accepts a narrower input language. Confirm the input format first."),
    "none": ("Equality comparison with None", "improvement", "Readability", "Equality may invoke a custom comparison method. An identity check tests for the single None object directly.", "Use is None or is not None.", "Objects with custom equality may produce a different result."),
    "loop": ("Unconditional loop", "improvement", "Control flow", "The loop condition alone cannot terminate the loop. No direct break, return or raise was found in its body.", "Check the intended stopping condition and how callers cancel this work.", "A service loop may be deliberate. Calls inside it may also exit."),
    "java_string": ("String reference comparison", "medium", "Correctness", "The comparison checks object identity. Equal text in different String objects can yield an unexpected result.", "For two strings, call equals on the literal or use Objects.equals for nullable values.", "Confirm that text equality is intended and that the other operand represents a string."),
    "java_broad": ("Broad exception handler", "improvement", "Exception handling", "A broad catch can combine failures that require different recovery actions.", "Catch the specific exceptions handled here, or explain this boundary.", "A top-level error boundary can legitimately catch broadly."),
    "java_empty": ("Empty exception handler", "medium", "Exception handling", "This block discards the failure. The caller may continue without knowing the operation failed.", "Handle the exception, propagate it, or document why ignoring this failure is safe.", "Logging or rethrowing can change observable behaviour."),
    "java_print": ("Direct console output", "improvement", "Maintainability", "Direct console output bypasses configurable logging in applications that use a logger.", "Keep intentional command-line output. Use the project logger for diagnostics.", "Switching output streams may change command-line behaviour."),
}
SEVERITIES = ("high", "medium", "improvement")


RULE_CONTEXT = {
    'syntax': (
        'The Python parser could not read the source at or immediately before the reported line.',
        'This finding applies whenever Python tries to import or run this file.',
        'Python will not run this file until the syntax error is fixed.',
        'Correcting the syntax lets Python parse the file so it can run and be tested.',
    ),
    'dynamic': (
        'eval() or exec() treats a string as executable Python source.',
        'The security risk depends on whether user-controlled or otherwise untrusted text can reach this call.',
        'If untrusted text reaches this call, it could execute commands as part of the program.',
        'Parsing input as data avoids executing it as code.',
    ),
    'mutable': (
        'Python creates a default list, dictionary or set once when the function is defined, then reuses that object.',
        'This matters when a call omits the argument and the function or its caller mutates the shared object.',
        'Later calls may see data left by earlier calls, causing unexpected results.',
        'Creating a fresh object per call prevents state from leaking between calls.',
    ),
    'none': (
        'Equality can call user-defined comparison logic.',
        'One side is None and the comparison uses equality.',
        'A custom equality method can change the outcome.',
        'An identity check directly tests whether the object is None.',
    ),
    'bare': (
        'The handler catches a wide range of exceptions instead of naming the failures the code can recover from.',
        'This matters when an unrelated programming or system error occurs inside the protected block.',
        'Unexpected failures may be caught or hidden, making a real problem harder to find.',
        'Handling only expected exceptions keeps unrelated failures visible.',
    ),
    'java_empty': (
        'The exception handler has no visible statement that handles or records the caught failure.',
        'This matters when the protected operation actually fails and later code assumes it succeeded.',
        'The program may continue without noticing that an operation failed.',
        'Handling or recording the failure makes the outcome easier to understand and recover from.',
    ),
    'loop': (
        'The source uses while True, so termination is not expressed in the loop condition.',
        'This is a concern only if every execution path can fail to reach a break or return.',
        'If no reachable break or return occurs, the loop may not finish.',
        'A clear termination condition helps the loop finish when intended.',
    ),
    'java_print': (
        'The code writes directly to standard output or error.',
        'This may matter in applications that use a logging system, capture console output, or should not reveal diagnostics to end users.',
        'Debug output may clutter the console or bypass application logging controls.',
        'Using the project logger makes diagnostic output easier to manage.',
    ),
    'java_broad': (
        'The handler catches a wide range of exceptions instead of naming the failures the code can recover from.',
        'This matters when an unrelated programming or system error occurs inside the protected block.',
        'Unexpected failures may be caught or hidden, making a real problem harder to find.',
        'Handling only expected exceptions keeps unrelated failures visible.',
    ),
    'java_string': (
        'Java reference equality compares object identity.',
        'The operands are intended to represent equal text.',
        'Two distinct String instances can compare unequal despite identical content.',
        'Calling equals on the literal compares text and accepts a null argument.',
    ),
    'zero': (
        'The divisor is the numeric literal zero.',
        'Execution reaches this expression with built-in numeric operands.',
        'The calculation raises ZeroDivisionError.',
        'Defining the zero-input case makes the calculation predictable for callers.',
    ),
}


VERIFICATION = {
    "syntax": "Parse the corrected file, then run the tests for the code around the reported line.",
    "zero": "Exercise the calculation with zero and a nonzero denominator. Check the result or exception against the function’s contract.",
    "mutable": "Call the function twice with the argument omitted. A mutation in the first call should leave the second call independent. Also try an explicitly supplied collection.",
    "bare": "Trigger a failure that this handler should recover from, then one that should propagate. Assert both outcomes.",
    "dynamic": "Try a valid input in the supported data format and a malformed input. Check that the parser rejects the malformed input and that valid data retains its meaning.",
    "none": "Try None, an ordinary value and an object with custom equality. Check which inputs should enter this branch.",
    "loop": "Exercise the normal stopping or cancellation path with a bounded test. Check that the loop exits and releases its resources.",
    "java_string": "Compare distinct String objects containing equal text. Also test different text and a null value if the method accepts one.",
    "java_broad": "Trigger one expected exception and one unexpected exception. Check the intended recovery and propagation paths.",
    "java_empty": "Trigger the caught exception. Assert what the caller observes and whether processing should continue.",
    "java_print": "Capture the command’s output and diagnostics. Check their streams and whether disabled logging suppresses diagnostics.",
}


def finding(rule, line, **extra):
    title, severity, category, message, step, limitation = RULES[rule]
    cause, condition, consequence, benefit = RULE_CONTEXT[rule]
    kind = "potential_defect" if rule in {"syntax","zero","mutable","dynamic","java_empty","loop"} else "improvement_suggestion"
    return dict(rule=rule, title=title, severity="low" if severity == "improvement" else severity,
                display_severity=severity, category=category, kind=kind, cause=cause, condition=condition,
                consequence=consequence, benefit=benefit, tradeoff=limitation, confidence=None, source="static_analysis",
                line=line, message=message, next_step=step, limitation=limitation, verification=VERIFICATION[rule],
                origin="Static check", example="", **extra)


class Checks(ast.NodeVisitor):
    def __init__(self, root=None, lines=()):
        self.root = root
        self.lines = lines
        self.items = []

    def located(self, rule, node):
        item = finding(rule, node.lineno)
        if self.lines and node.lineno == node.end_lineno:
            raw = self.lines[node.lineno-1].encode("utf-8")
            item["column"] = len(raw[:node.col_offset].decode("utf-8")) + 1
            item["end_column"] = len(raw[:node.end_col_offset].decode("utf-8")) + 1
        return item

    def visit_FunctionDef(self, node):
        if node is not self.root:
            return
        args = node.args
        positional = args.posonlyargs + args.args
        pairs = list(zip(positional[len(positional) - len(args.defaults):], args.defaults))
        for arg, default in pairs + list(zip(args.kwonlyargs, args.kw_defaults)):
            if not isinstance(default, (ast.List, ast.Set, ast.Dict)):
                continue
            item = self.located("mutable", default)
            # Offer a direct edit only for an ordinary, one-line, unannotated signature.
            if (self.lines and node.lineno == default.lineno and not arg.annotation
                    and node.body[0].lineno > node.lineno and ast.get_docstring(node) is None):
                line = self.lines[node.lineno - 1]
                before = line.encode()[:default.col_offset].decode()
                after = line.encode()[default.end_col_offset:].decode()
                literal = line.encode()[default.col_offset:default.end_col_offset].decode()
                if re.fullmatch(r"\[\s*\]|\{\s*\}", literal):
                    indent = re.match(r"[ \t]*", self.lines[node.body[0].lineno - 1])[0]
                    unit = indent[len(re.match(r"[ \t]*", line)[0]):]
                    item["replacement"] = (before + "None" + after + "\n" + indent + "if "
                                           + arg.arg + " is None:\n" + indent + unit + arg.arg + " = " + literal)
            self.items.append(item)
        for child in node.body:
            self.visit(child)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ExceptHandler(self, node):
        if node.type is None:
            self.items.append(finding("bare", node.lineno))
        self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
            self.items.append(self.located("dynamic", node.func))
        self.generic_visit(node)

    def visit_Compare(self, node):
        for left, op, right in zip([node.left, *node.comparators], node.ops, node.comparators):
            if not isinstance(op, (ast.Eq, ast.NotEq)):
                continue
            if not any(isinstance(n, ast.Constant) and n.value is None for n in (left, right)):
                continue
            item = finding("none", left.end_lineno)
            if self.lines:
                operator = "==" if isinstance(op, ast.Eq) else "!="
                # Between the two AST operands, only grouping, whitespace, comments
                # and the comparison operator can occur. Ignore comment contents.
                for line_number in range(left.end_lineno, right.lineno+1):
                    raw = self.lines[line_number-1].encode("utf-8")
                    start = left.end_col_offset if line_number == left.end_lineno else 0
                    end = right.col_offset if line_number == right.lineno else len(raw)
                    gap = raw[start:end].split(b"#", 1)[0]
                    offset = gap.find(operator.encode())
                    if offset < 0:
                        continue
                    column = len(raw[:start+offset].decode("utf-8")) + 1
                    item.update(line=line_number, column=column, end_column=column+2)
                    if left.end_lineno == right.lineno and len(node.ops) == 1 and gap.strip() == operator.encode():
                        edit = b" is " if operator == "==" else b" is not "
                        item["replacement"] = (raw[:start] + edit + raw[end:]).decode("utf-8")
                    break
            self.items.append(item)
        self.generic_visit(node)

    def visit_BinOp(self, node):
        string_format = (isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant)
                         and isinstance(node.left.value, (str, bytes)))
        if (not string_format and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
                and isinstance(node.right, ast.Constant) and type(node.right.value) in (int, float)
                and node.right.value == 0):
            self.items.append(self.located("zero", node.right))
        self.generic_visit(node)

    def visit_While(self, node):
        if isinstance(node.test, ast.Constant) and node.test.value is True:
            pending = list(node.body)
            while pending:
                child = pending.pop()
                if isinstance(child, (ast.Return, ast.Raise, ast.Break)):
                    break
                if not isinstance(child, (ast.For, ast.AsyncFor, ast.While, ast.FunctionDef,
                                          ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    pending.extend(ast.iter_child_nodes(child))
            else:
                self.items.append(finding("loop", node.lineno))
        self.generic_visit(node)


JAVA_TOKENS = re.compile(r'//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)|"""[\s\S]*?(?:"""|\Z)|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'')
JAVA_CHECKS = {
    "java_string": re.compile(r'(?:\b[A-Za-z_$][\w$]*\s*(?:==|!=)\s*\x01|\x01\s*(?:==|!=)\s*[A-Za-z_$])'),
    "java_broad": re.compile(r'\bcatch\s*\(\s*(?:final\s+)?(?:java\.lang\.)?(?:Exception|Throwable)\b'),
    "java_empty": re.compile(r'\bcatch\s*\([^)]*\)\s*\{\s*\}'),
    "java_print": re.compile(r'\bSystem\s*\.\s*(?:out|err)\s*\.\s*print(?:ln)?\s*\('),
}


def java_scan(source):
    def mask_token(match):
        token = match[0]
        blank = re.sub(r'[^\n]', ' ', token)
        return '\x01' + blank[1:] if token.startswith('"') else blank

    marked = JAVA_TOKENS.sub(mask_token, source)
    starts = [0] + [m.end() for m in re.finditer('\n', source)]
    alerts = []
    for rule, pattern in JAVA_CHECKS.items():
        for match in pattern.finditer(marked):
            line = bisect_right(starts, match.start())
            item = finding(rule, line)
            if rule == "java_string":
                original = source[starts[line - 1]:starts[line] if line < len(starts) else None].rstrip("\r\n")
                # Only rewrite complete, simple one-line conditions with a literal and a name.
                literal = r'"(?:\\.|[^"\\])*"'
                name = r'[A-Za-z_$][\w$]*'
                simple = re.fullmatch(r'(\s*(?:if|while)\s*\(\s*)(' + name + '|' + literal
                                      + r')\s*(==|!=)\s*(' + name + '|' + literal + r')(\s*\)\s*\{?\s*)', original)
                if simple and (simple[2].startswith('"') != simple[4].startswith('"')):
                    string, var = (simple[2], simple[4]) if simple[2].startswith('"') else (simple[4], simple[2])
                    item["replacement"] = simple[1] + ("!" if simple[3] == "!=" else "") + string + ".equals(" + var + ")" + simple[5]
            alerts.append(item)
    return marked.replace('\x01', ' '), starts, sorted(alerts, key=lambda a: a['line'])
