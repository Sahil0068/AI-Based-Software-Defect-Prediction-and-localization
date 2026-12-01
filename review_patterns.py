"""Narrow source patterns for the interactive Python review."""
import ast


def name_of(node):
    return node.id if isinstance(node, ast.Name) else None


def local_review(function, lines):
    args = {arg.arg for arg in function.args.posonlyargs + function.args.args + function.args.kwonlyargs}
    body = function.body
    if ast.get_docstring(function) is not None:
        body = body[1:]
    if not body:
        return []
    result = []
    last = body[-1]
    if not isinstance(last, ast.Return):
        return []
    value = last.value
    if len(body) == 1 and last.lineno > function.lineno and last.lineno == last.end_lineno:
        if isinstance(value, ast.BinOp) and isinstance(value.op, (ast.Div, ast.FloorDiv)) and name_of(value.right) in args:
            param = value.right.id
            result.append(guard_review(last, lines, param + ' == 0', 'ZeroDivisionError',
                'Potential division by zero', 'For numeric inputs, a zero denominator raises ZeroDivisionError.',
                'Choose how callers should handle a zero denominator.', 'Denominator must be nonzero',
                'Try a zero and a nonzero denominator. Assert the expected exception and a known quotient.'))
        if isinstance(value, ast.Subscript) and name_of(value.value) in args and isinstance(value.slice, ast.Constant) and type(value.slice.value) is int and value.slice.value == 0:
            param = value.value.id
            result.append(guard_review(last, lines, 'not ' + param, 'IndexError',
                'First item may be missing', 'Accessing index zero in an empty list or tuple raises IndexError.',
                'Decide how an empty sequence should be handled.', 'Expected a nonempty sequence',
                'Try an empty sequence and a one-item sequence. Assert the expected exception and returned first item.'))
    # Match the whole accumulation algorithm before suggesting a replacement.
    if len(body) != 3:
        return result
    init, loop, ret = body
    if not isinstance(init, ast.Assign) or len(init.targets) != 1 or not isinstance(init.value, ast.Constant) or type(init.value.value) is not int or init.value.value != 0:
        return result
    total = name_of(init.targets[0])
    if not total or name_of(ret.value) != total or not isinstance(loop, ast.For) or loop.orelse or len(loop.body) != 1:
        return result
    step = loop.body[0]
    if not isinstance(step, ast.AugAssign) or not isinstance(step.op, ast.Add) or name_of(step.target) != total:
        return result
    sequence = next((p for p in sorted(args) if ast.unparse(loop.iter) == f'range(len({p}))' and ast.unparse(step.value) == f'{p}[{name_of(loop.target)}]'), None)
    if sequence and len({sequence, total, name_of(loop.target)}) == 3:
        indent = lines[init.lineno-1][:init.col_offset]
        result.append(dict(line=init.lineno, end_line=ret.end_lineno, title='Simplify numeric accumulation',
            severity='low', category='Readability', kind='improvement_suggestion',
            message='The loop uses an index solely to add each element to a running total.',
            next_step='For an ordinary numeric sequence, consider the built-in sum function.',
            replacement=indent + f'return sum({sequence})',
            benefit='The replacement expresses the calculation in one line.',
            verification='Compare the result for an empty sequence and representative values, including the numeric types supported by this function.',
            tradeoff='Check custom numeric types, floating-point rounding and shadowed built-ins before applying.'))
    return result


def guard_review(node, lines, condition, exception, title, consequence, guidance, message, verification):
    source = lines[node.lineno-1]
    indent = source[:len(source)-len(source.lstrip())]
    return dict(line=node.lineno, title=title, category='Correctness', severity='high',
                kind='potential_defect', message=consequence, consequence=consequence,
                next_step=guidance, verification=verification, benefit='An explicit guard gives the caller a more specific error message.',
                tradeoff='This example changes the exception message. Confirm the input contract and test it.',
                replacement=f'{indent}if {condition}:\n{indent}    raise {exception}("{message}")\n{source}')

