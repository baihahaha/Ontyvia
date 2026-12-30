"""The Ontyvia expression language.

Small, typed, side-effect free and always terminating. Evaluation is
three-valued: a value that could not be obtained is UNKNOWN, and UNKNOWN never
silently turns into true or false.

    count(filter(customer.subjectOf, c => c.status != 'closed')) == 0
    all(transactions, t => customer in t.containedIn.ownedBy)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Protocol

from ontyvia.errors import OntyviaError

MAX_STEPS = 200_000
MAX_DEPTH = 60


class ExprError(OntyviaError):
    code = "expression_error"


class _Unknown:
    def __repr__(self):
        return "UNKNOWN"

    def __bool__(self):
        raise TypeError("UNKNOWN has no truth value; handle it explicitly")


UNKNOWN = _Unknown()


# ---------------------------------------------------------------- types

@dataclass(frozen=True)
class T:
    """A static type. `arg` is the object type of a ref/set or the item type of a list."""

    name: str
    arg: Any = None
    values: tuple[str, ...] | None = None

    def __str__(self):
        return f"{self.name}<{self.arg}>" if self.arg else self.name

    @property
    def is_collection(self):
        return self.name in ("object-set", "list")


BOOL, STRING, INTEGER, DECIMAL = T("boolean"), T("string"), T("integer"), T("decimal")
DATE, TIMESTAMP, NULL = T("date"), T("timestamp"), T("null")
NUMERIC = {"integer", "decimal"}
TEXTUAL = {"string", "enum"}


def comparable(a: T, b: T, subtype=lambda x, y: x == y) -> bool:
    if "null" in (a.name, b.name):
        return True
    if a.name in NUMERIC and b.name in NUMERIC:
        return True
    if a.name in TEXTUAL and b.name in TEXTUAL:
        return True
    if a.name == b.name == "object-ref":
        return subtype(a.arg, b.arg) or subtype(b.arg, a.arg)
    return a.name == b.name and not a.is_collection


# ---------------------------------------------------------------- AST

@dataclass
class Node:
    pass


@dataclass
class Lit(Node):
    value: Any
    type: T


@dataclass
class ListLit(Node):
    items: list[Node]


@dataclass
class Var(Node):
    name: str


@dataclass
class Get(Node):
    base: Node
    name: str
    owner: str | None = None  # static object type, set by the checker
    is_relationship: bool = False
    to_one: bool = False


@dataclass
class Call(Node):
    name: str
    args: list[Node]
    target: str | None = None  # qualified function name, set by the checker


@dataclass
class Lambda(Node):
    var: str
    body: Node


@dataclass
class Unary(Node):
    op: str
    operand: Node


@dataclass
class Binary(Node):
    op: str
    left: Node
    right: Node


# ---------------------------------------------------------------- parser

TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+(?:\.\d+)?)|(?P<str>'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")|(?P<name>[A-Za-z_]\w*)"
    r"|(?P<op>=>|==|!=|<=|>=|&&|\|\||[-+*/<>!().,\[\]]))"
)
PRECEDENCE = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 3, "<=": 3, ">": 3, ">=": 3, "in": 3,
              "+": 4, "-": 4, "*": 5, "/": 5}
WORD_OPS = {"and": "&&", "or": "||", "in": "in"}


class Parser:
    def __init__(self, text: str):
        if len(text) > 4000:
            raise ExprError("Expression is longer than 4000 characters")
        self.tokens, pos = [], 0
        while pos < len(text.rstrip()):
            m = TOKEN.match(text, pos)
            if not m:
                raise ExprError(f"Unexpected character {text[pos:].strip()[:1]!r} at position {pos}")
            self.tokens.append((m.lastgroup, m.group(m.lastgroup)))
            pos = m.end()
        self.tokens.append(("end", "end of expression"))
        self.i = 0
        self.depth = 0

    def peek(self):
        return self.tokens[self.i]

    def next(self):
        token = self.tokens[self.i]
        self.i += 1
        return token

    def accept(self, op):
        if self.peek() == ("op", op):
            self.i += 1
            return True
        return False

    def expect(self, op):
        if not self.accept(op):
            raise ExprError(f"Expected {op!r} but found {self.peek()[1]!r}")

    def parse(self) -> Node:
        node = self.binary(0)
        if self.peek()[0] != "end":
            raise ExprError(f"Unexpected {self.peek()[1]!r}")
        return node

    def binary(self, min_prec) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExprError("Expression is nested too deeply")
        left = self.unary()
        while True:
            kind, value = self.peek()
            op = WORD_OPS.get(value) if kind == "name" else value if kind == "op" else None
            prec = PRECEDENCE.get(op)
            if prec is None or prec <= min_prec:
                break
            self.next()
            right = self.binary(prec)
            if prec == 3 and isinstance(left, Binary) and PRECEDENCE[left.op] == 3:
                raise ExprError("Comparisons cannot be chained; use && between them")
            left = Binary(op, left, right)
        self.depth -= 1
        return left

    def unary(self) -> Node:
        if self.accept("!") or (self.peek() == ("name", "not") and self.next()):
            return Unary("!", self.unary_operand())
        if self.accept("-"):
            return Unary("-", self.unary_operand())
        return self.postfix(self.primary())

    def unary_operand(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise ExprError("Expression is nested too deeply")
        node = self.unary()
        self.depth -= 1
        return node

    def postfix(self, node) -> Node:
        while True:
            if self.accept("."):
                kind, name = self.next()
                if kind != "name":
                    raise ExprError(f"Expected a name after '.', found {name!r}")
                node = Get(node, name)
            elif self.peek() == ("op", "(") and (path := _path(node)):
                self.next()
                node = Call(path, self.arguments(")"))
            else:
                return node

    def arguments(self, close):
        args = []
        if self.accept(close):
            return args
        while True:
            if self.peek()[0] == "name" and self.tokens[self.i + 1] == ("op", "=>"):
                var = self.next()[1]
                self.next()
                args.append(Lambda(var, self.binary(0)))
            else:
                args.append(self.binary(0))
            if self.accept(close):
                return args
            self.expect(",")

    def primary(self) -> Node:
        kind, value = self.next()
        if kind == "num":
            return Lit(Decimal(value), DECIMAL) if "." in value else Lit(int(value), INTEGER)
        if kind == "str":
            return Lit(re.sub(r"\\(.)", r"\1", value[1:-1]), STRING)
        if kind == "name":
            if value in ("true", "false"):
                return Lit(value == "true", BOOL)
            if value == "null":
                return Lit(None, NULL)
            return Var(value)
        if (kind, value) == ("op", "("):
            node = self.binary(0)
            self.expect(")")
            return node
        if (kind, value) == ("op", "["):
            return ListLit(self.arguments("]"))
        raise ExprError(f"Unexpected {value!r}")


def _path(node) -> str | None:
    if isinstance(node, Var):
        return node.name
    if isinstance(node, Get) and (base := _path(node.base)):
        return f"{base}.{node.name}"
    return None


def parse(text: str) -> Node:
    return Parser(text).parse()


# ---------------------------------------------------------------- checker

class TypeEnv(Protocol):
    def member(self, object_type: str, name: str) -> tuple[str, T, str] | None:
        """(`property`|`relationship`, type, dependency name) for a member of an object type."""

    def function(self, name: str) -> tuple[str, dict[str, T], T] | None: ...

    def assignable(self, source: T, target: T) -> bool: ...


SET_FUNCS = {"count", "exists", "all", "any", "filter", "sum", "avg", "min", "max"}


@dataclass
class Checker:
    env: TypeEnv
    variables: dict[str, T]
    reads: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)

    def check(self, node: Node) -> T:
        return getattr(self, f"_{type(node).__name__.lower()}")(node)

    def _lit(self, n):
        return n.type

    def _listlit(self, n):
        if not n.items:
            raise ExprError("An empty list has no type")
        types = [self.check(i) for i in n.items]
        if not all(comparable(types[0], t) for t in types):
            raise ExprError("List items must have the same type")
        return T("list", types[0])

    def _var(self, n):
        if n.name not in self.variables:
            raise ExprError(f"Unknown name {n.name!r}. Available: {', '.join(sorted(self.variables)) or 'none'}")
        return self.variables[n.name]

    def _get(self, n):
        base = self.check(n.base)
        if base.name not in ("object-ref", "object-set"):
            raise ExprError(f"Cannot read {n.name!r} from a value of type {base}")
        found = self.env.member(base.arg, n.name)
        if not found:
            raise ExprError(f"{base.arg} has no property or relationship named {n.name!r}")
        kind, t, dependency = found
        n.owner, n.is_relationship = base.arg, kind == "relationship"
        n.to_one = n.is_relationship and t.name == "object-ref"
        self.reads.add(dependency)
        if base.name == "object-set":
            return T("object-set", t.arg) if n.is_relationship else T("list", t.arg if t.name == "list" else t)
        return t

    def _lambda(self, n):
        raise ExprError("A lambda (x => ...) is only allowed as an argument of a set function")

    def _unary(self, n):
        t = self.check(n.operand)
        if n.op == "!" and t != BOOL:
            raise ExprError(f"'!' needs a boolean, not {t}")
        if n.op == "-" and t.name not in NUMERIC:
            raise ExprError(f"'-' needs a number, not {t}")
        return t

    def _binary(self, n):
        a, b = self.check(n.left), self.check(n.right)
        if n.op in ("&&", "||"):
            if a != BOOL or b != BOOL:
                raise ExprError(f"{n.op!r} needs booleans, not {a} and {b}")
            return BOOL
        if n.op == "in":
            if not b.is_collection:
                raise ExprError(f"'in' needs a collection on the right, not {b}")
            item = T("object-ref", b.arg) if b.name == "object-set" else b.arg
            self._comparable(a, item, n)
            return BOOL
        if n.op in ("+", "-", "*", "/"):
            if a.name not in NUMERIC or b.name not in NUMERIC:
                raise ExprError(f"{n.op!r} needs numbers, not {a} and {b}")
            return DECIMAL if n.op == "/" or "decimal" in (a.name, b.name) else INTEGER
        self._comparable(a, b, n)
        if n.op not in ("==", "!=") and (a.name in ("object-ref", "boolean") or "null" in (a.name, b.name)):
            raise ExprError(f"{n.op!r} cannot order values of type {a} and {b}")
        return BOOL

    def _comparable(self, a, b, n):
        def subtype(x, y):
            return self.env.assignable(T("object-ref", x), T("object-ref", y))

        if not comparable(a, b, subtype):
            raise ExprError(f"Cannot compare {a} with {b}")
        for t, other in ((a, n.right), (b, n.left)):
            literals = other.items if isinstance(other, ListLit) else [other]
            for lit in literals:
                if t.values and isinstance(lit, Lit) and lit.value is not None and lit.value not in t.values:
                    raise ExprError(f"{lit.value!r} is not one of {', '.join(t.values)}")

    def _call(self, n):
        if n.name in SET_FUNCS:
            return self._set_function(n)
        if n.name == "coalesce":
            if len(n.args) != 2:
                raise ExprError("coalesce takes two arguments")
            a, b = (self.check(x) for x in n.args)
            if not comparable(a, b) or a.is_collection:
                raise ExprError(f"coalesce arguments differ in type: {a} and {b}")
            return b if a == NULL else a
        if n.name == "now":
            if n.args:
                raise ExprError("now takes no arguments")
            return TIMESTAMP
        if n.name == "days_since":
            if len(n.args) != 1 or self.check(n.args[0]).name not in ("date", "timestamp"):
                raise ExprError("days_since takes one date or timestamp")
            return INTEGER
        found = self.env.function(n.name)
        if not found:
            raise ExprError(f"Unknown function {n.name!r}")
        n.target, params, output = found
        if len(n.args) != len(params):
            raise ExprError(f"{n.name} takes {len(params)} argument(s), got {len(n.args)}")
        for arg, (pname, ptype) in zip(n.args, params.items()):
            actual = self.check(arg)
            if not self.env.assignable(actual, ptype):
                raise ExprError(f"{n.name}: argument {pname!r} must be {ptype}, not {actual}")
        self.calls.add(n.target)
        return output

    def _set_function(self, n):
        needs_lambda = n.name in ("all", "any", "filter")
        if len(n.args) not in ((2,) if needs_lambda else (1, 2)):
            raise ExprError(f"{n.name} takes a collection" + (" and a condition" if needs_lambda else ""))
        coll = self.check(n.args[0])
        if isinstance(n.args[0], Get) and n.args[0].to_one:
            # A relationship with at most one target is a collection of none or one here.
            n.args[0].to_one, coll = False, T("object-set", coll.arg)
        if not coll.is_collection:
            raise ExprError(f"{n.name} needs a collection, not {coll}")
        item = T("object-ref", coll.arg) if coll.name == "object-set" else coll.arg
        result = item
        if len(n.args) == 2:
            lam = n.args[1]
            if not isinstance(lam, Lambda):
                raise ExprError(f"{n.name}: the second argument must look like x => ...")
            if lam.var in self.variables:
                raise ExprError(f"{lam.var!r} is already defined")
            inner = Checker(self.env, {**self.variables, lam.var: item}, self.reads, self.calls)
            result = inner.check(lam.body)
            if n.name in ("all", "any", "filter", "count", "exists") and result != BOOL:
                raise ExprError(f"{n.name}: the condition must be boolean, not {result}")
        if n.name in ("all", "any", "exists"):
            return BOOL
        if n.name == "count":
            return INTEGER
        if n.name == "filter":
            return coll
        if n.name in ("sum", "avg") and result.name not in NUMERIC:
            raise ExprError(f"{n.name} needs numbers, not {result}")
        if result.name in ("object-ref", "boolean", "list", "object-set"):
            raise ExprError(f"{n.name} cannot be applied to {result}")
        return DECIMAL if n.name == "avg" else result


# ---------------------------------------------------------------- evaluator

class Items(list):
    """A collection that knows whether it is complete."""

    def __init__(self, items=(), complete=True):
        super().__init__(items)
        self.complete = complete


class EvalEnv(Protocol):
    def prefetch(self, refs: list) -> None: ...
    def property(self, ref, owner: str, name: str) -> Any: ...
    def traverse(self, refs: list, owner: str, name: str) -> Items: ...
    def call(self, function: str, args: list) -> Any: ...


class Evaluator:
    def __init__(self, env: EvalEnv):
        self.env = env
        self.steps = 0

    def eval(self, node: Node, scope: dict[str, Any]) -> Any:
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise ExprError("Expression exceeded its evaluation budget")
        match node:
            case Lit():
                return node.value
            case ListLit():
                return Items(self.eval(i, scope) for i in node.items)
            case Var():
                return scope[node.name]
            case Get():
                return self._get(node, scope)
            case Unary(op="!"):
                v = self.eval(node.operand, scope)
                return v if v is UNKNOWN else UNKNOWN if v is None else not v
            case Unary():
                v = self.eval(node.operand, scope)
                return UNKNOWN if v is UNKNOWN or v is None else -v
            case Binary():
                return self._binary(node, scope)
            case Call():
                return self._call(node, scope)
        raise ExprError(f"Cannot evaluate {type(node).__name__}")

    def _get(self, node, scope):
        base = self.eval(node.base, scope)
        if base is UNKNOWN or base is None:
            return base
        if node.is_relationship:
            refs = list(base) if isinstance(base, Items) else [base]
            found = self.env.traverse(refs, node.owner, node.name)
            if isinstance(base, Items):
                found.complete = found.complete and base.complete
            elif node.to_one:
                # While part of the links cannot be read, the one found may not be the only one.
                return UNKNOWN if not found.complete else found[0] if found else None
            return found
        if isinstance(base, Items):
            self.env.prefetch(list(base))
            values = []
            for ref in base:
                v = self.env.property(ref, node.owner, node.name)
                values.extend(v if isinstance(v, Items) else [v])
            return Items(values, base.complete)
        return self.env.property(base, node.owner, node.name)

    def _binary(self, node, scope):
        op = node.op
        a = self.eval(node.left, scope)
        if op in ("&&", "||"):
            decisive = op == "||"
            a = UNKNOWN if a is None else a
            if a is decisive:
                return decisive
            b = self.eval(node.right, scope)
            b = UNKNOWN if b is None else b
            if b is decisive:
                return decisive
            return UNKNOWN if UNKNOWN in (a, b) else not decisive
        b = self.eval(node.right, scope)
        if op == "in":
            if a is UNKNOWN or b is UNKNOWN or b is None:
                return UNKNOWN
            if any(x is not UNKNOWN and x == a for x in b):
                return True
            return UNKNOWN if not b.complete or any(x is UNKNOWN for x in b) else False
        if a is UNKNOWN or b is UNKNOWN:
            return UNKNOWN
        if op == "==":
            return a == b
        if op == "!=":
            return a != b
        if a is None or b is None:
            return UNKNOWN
        if op == "/":
            return UNKNOWN if b == 0 else Decimal(a) / Decimal(b)
        return {
            "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
            "<": lambda: a < b, "<=": lambda: a <= b, ">": lambda: a > b, ">=": lambda: a >= b,
        }[op]()

    def _call(self, node, scope):
        name = node.name
        if name in SET_FUNCS:
            return self._set_function(node, scope)
        args = [self.eval(a, scope) for a in node.args]
        if name == "coalesce":
            return args[1] if args[0] is None else args[0]
        if name == "now":
            return datetime.now(UTC)
        if name == "days_since":
            v = args[0]
            if v is UNKNOWN or v is None:
                return UNKNOWN
            day = v.astimezone(UTC).date() if isinstance(v, datetime) else v
            return (datetime.now(UTC).date() - day).days
        return self.env.call(node.target, args)

    def _set_function(self, node, scope):
        name = node.name
        coll = self.eval(node.args[0], scope)
        if coll is UNKNOWN or coll is None:
            return UNKNOWN
        complete, items = coll.complete, list(coll)
        results = items
        if len(node.args) == 2:
            lam = node.args[1]
            self.env.prefetch(items)
            results = [self.eval(lam.body, {**scope, lam.var: x}) for x in items]
            results = [UNKNOWN if r is None else r for r in results]
        uncertain = not complete or any(r is UNKNOWN for r in results)
        if name in ("all", "any") or (name == "exists" and len(node.args) == 2):
            decisive = name != "all"
            if any(r is decisive for r in results):
                return decisive
            return UNKNOWN if uncertain else not decisive
        if name == "exists":
            return True if items else (False if complete else UNKNOWN)
        if name == "filter":
            return Items([x for x, r in zip(items, results) if r is True], not uncertain)
        if name == "count":
            if len(node.args) == 2:
                return UNKNOWN if uncertain else sum(r is True for r in results)
            return len(items) if complete else UNKNOWN
        if uncertain or any(r is None for r in results):
            return UNKNOWN
        if name == "sum":
            return sum(results)
        if not results:
            return None
        if name == "avg":
            return Decimal(sum(results)) / len(results)
        return min(results) if name == "min" else max(results)


def to_date(value) -> date:
    return date.fromisoformat(str(value)[:10])
