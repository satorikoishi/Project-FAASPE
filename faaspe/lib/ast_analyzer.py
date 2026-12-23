#!/usr/bin/env python3
"""Standalone AST analyzer for deriving FaaSPE access-depth RPN profiles.

The analyzer follows the paper algorithm: storage GET/PUT calls contribute
``1``, child expressions are joined with ``+``, and analyzable loop bounds
multiply the RPN generated inside the loop.
"""

import argparse
import ast
import csv
import json
import statistics
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


DEFAULT_STORAGE_METHODS = {"get", "put"}
IGNORED_PARAM_NAMES = {"self", "cls"}


class ASTAnalyzerError(ValueError):
    pass


@dataclass
class AnalysisResult:
    target: str
    rpn: str
    params: list
    unsupported: list


def join_rpn(lhs, rhs, op):
    if not lhs:
        return rhs
    if not rhs:
        return lhs
    return f"{lhs} {rhs} {op}"


def normalize_attr_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = normalize_attr_name(node.value)
        if base in IGNORED_PARAM_NAMES:
            return node.attr
        if base:
            return f"{base}.{node.attr}"
        return node.attr
    return None


def expression_to_rpn(node, params):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return str(node.value)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        name = normalize_attr_name(node)
        if name:
            return name
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = expression_to_rpn(node.operand, params)
        return f"0 {inner} -"
    if isinstance(node, ast.BinOp):
        op = {
            ast.Add: "+",
            ast.Sub: "-",
            ast.Mult: "*",
            ast.Div: "/",
            ast.FloorDiv: "/",
        }.get(type(node.op))
        if op is None:
            raise ASTAnalyzerError(f"unsupported binary operator: {type(node.op).__name__}")
        return join_rpn(expression_to_rpn(node.left, params), expression_to_rpn(node.right, params), op)
    raise ASTAnalyzerError(f"unsupported loop expression: {ast.dump(node, include_attributes=False)}")


class Analyzer:
    def __init__(self, storage_methods=None, fail_on_unsupported=False, assumptions=None):
        self.storage_methods = set(storage_methods or DEFAULT_STORAGE_METHODS)
        self.fail_on_unsupported = fail_on_unsupported
        self.assumptions = assumptions or {}
        self.unsupported = []

    def analyze_function(self, func_node, target="<function>"):
        self.unsupported = []
        params = [
            arg.arg
            for arg in list(func_node.args.posonlyargs) + list(func_node.args.args)
            if arg.arg not in IGNORED_PARAM_NAMES
        ]
        params.extend(arg.arg for arg in func_node.args.kwonlyargs)
        if func_node.args.vararg and func_node.args.vararg.arg not in IGNORED_PARAM_NAMES:
            params.append(func_node.args.vararg.arg)
        if func_node.args.kwarg and func_node.args.kwarg.arg not in IGNORED_PARAM_NAMES:
            params.append(func_node.args.kwarg.arg)
        return AnalysisResult(
            target=target,
            rpn=self._analyze_children(func_node.body),
            params=params,
            unsupported=list(self.unsupported),
        )

    def _record_unsupported(self, message):
        if self.fail_on_unsupported:
            raise ASTAnalyzerError(message)
        self.unsupported.append(message)

    def _analyze_children(self, children):
        rpn = ""
        for child in children:
            rpn = join_rpn(rpn, self.generate_rpn(child), "+")
        return rpn

    def generate_rpn(self, node):
        if self._is_storage_access_call(node):
            return "1"

        if isinstance(node, ast.For):
            child_rpn = self._analyze_children(node.body)
            if not child_rpn:
                return ""
            loop_count = self._for_loop_count(node)
            if not loop_count:
                self._record_unsupported(f"unsupported for-loop bound at line {getattr(node, 'lineno', '?')}")
                return child_rpn
            return join_rpn(child_rpn, loop_count, "*")

        if isinstance(node, ast.While):
            child_rpn = self._analyze_children(node.body)
            if child_rpn:
                self._record_unsupported(f"unsupported while-loop bound at line {getattr(node, 'lineno', '?')}")
            return child_rpn

        if isinstance(node, ast.If):
            assumed = self._assumed_branch(node.test)
            if assumed is True:
                return self._analyze_children(node.body)
            if assumed is False:
                return self._analyze_children(node.orelse)
            return join_rpn(self._analyze_children(node.body), self._analyze_children(node.orelse), "+")

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return ""

        return self._analyze_children(ast.iter_child_nodes(node))

    def _is_storage_access_call(self, node):
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in self.storage_methods:
            return True
        return isinstance(func, ast.Name) and func.id in self.storage_methods

    def _assumed_branch(self, test):
        if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1):
            return None
        lhs = normalize_attr_name(test.left)
        rhs = self._constant_value(test.comparators[0])
        if lhs is None or rhs is None or lhs not in self.assumptions:
            return None
        matched = str(self.assumptions[lhs]) == str(rhs)
        if isinstance(test.ops[0], ast.Eq):
            return matched
        if isinstance(test.ops[0], ast.NotEq):
            return not matched
        return None

    def _constant_value(self, node):
        if isinstance(node, ast.Constant):
            return node.value
        return None

    def _for_loop_count(self, node):
        call = node.iter
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "range"):
            return None
        args = call.args
        if len(args) == 1:
            return expression_to_rpn(args[0], [])
        if len(args) == 2:
            start = expression_to_rpn(args[0], [])
            stop = expression_to_rpn(args[1], [])
            return join_rpn(stop, start, "-")
        if len(args) == 3:
            start = expression_to_rpn(args[0], [])
            stop = expression_to_rpn(args[1], [])
            step = expression_to_rpn(args[2], [])
            distance = join_rpn(stop, start, "-")
            return join_rpn(distance, step, "/")
        return None


def parse_target(spec):
    if ":" not in spec:
        return Path(spec), None
    path, target = spec.split(":", 1)
    return Path(path), target or None


def iter_functions(tree, target=None):
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        names = [node.name]
        parent = parents.get(node)
        while isinstance(parent, ast.ClassDef):
            names.insert(0, parent.name)
            parent = parents.get(parent)
        qualified = ".".join(names)
        if target is None or target in {node.name, qualified}:
            yield qualified, node


def analyze_file(path, target=None, storage_methods=None, fail_on_unsupported=False, assumptions=None):
    source = Path(path).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    analyzer = Analyzer(
        storage_methods=storage_methods,
        fail_on_unsupported=fail_on_unsupported,
        assumptions=assumptions,
    )
    results = []
    for qualified, func_node in iter_functions(tree, target):
        results.append(analyzer.analyze_function(func_node, f"{path}:{qualified}"))
    if target and not results:
        raise ASTAnalyzerError(f"function target not found: {path}:{target}")
    return results


def percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[index]


def measure_targets(target_specs, iterations, warmup, storage_methods, fail_on_unsupported, assumptions):
    prepared = []
    for spec in target_specs:
        path, target = parse_target(spec)
        source = path.read_text(encoding="utf-8")
        prepared.append((spec, path, target, source))

    rows = []
    for spec, path, target, source in prepared:
        for _ in range(warmup):
            tree = ast.parse(source, filename=str(path))
            funcs = list(iter_functions(tree, target))
            analyzer = Analyzer(
                storage_methods=storage_methods,
                fail_on_unsupported=fail_on_unsupported,
                assumptions=assumptions,
            )
            for qualified, func_node in funcs:
                analyzer.analyze_function(func_node, f"{path}:{qualified}")

        for iteration in range(iterations):
            started = time.perf_counter_ns()
            tree = ast.parse(source, filename=str(path))
            funcs = list(iter_functions(tree, target))
            results = []
            analyzer = Analyzer(
                storage_methods=storage_methods,
                fail_on_unsupported=fail_on_unsupported,
                assumptions=assumptions,
            )
            for qualified, func_node in funcs:
                results.append(analyzer.analyze_function(func_node, f"{path}:{qualified}"))
            elapsed_us = (time.perf_counter_ns() - started) / 1000.0
            if target and not results:
                raise ASTAnalyzerError(f"function target not found: {spec}")
            for result in results:
                rows.append(
                    {
                        "input": spec,
                        "target": result.target,
                        "iteration": iteration,
                        "latency_us": f"{elapsed_us:.3f}",
                        "rpn": result.rpn,
                        "params": " ".join(result.params),
                        "unsupported": "; ".join(result.unsupported),
                    }
                )
    return rows


def summarize(rows):
    by_target = {}
    for row in rows:
        by_target.setdefault(row["target"], []).append(float(row["latency_us"]))
    summary = []
    for target, values in sorted(by_target.items()):
        summary.append(
            {
                "target": target,
                "count": len(values),
                "min_us": f"{min(values):.3f}",
                "median_us": f"{statistics.median(values):.3f}",
                "p95_us": f"{percentile(values, 95):.3f}",
                "mean_us": f"{statistics.mean(values):.3f}",
                "max_us": f"{max(values):.3f}",
            }
        )
    return summary


def write_csv(path, rows, fieldnames):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def parse_assumptions(items):
    assumptions = {}
    for item in items or []:
        if "=" not in item:
            raise ASTAnalyzerError(f"assumption must be NAME=VALUE: {item}")
        key, value = item.split("=", 1)
        assumptions[key.strip()] = value.strip()
    return assumptions


def default_output_dir():
    root = Path(__file__).resolve().parents[1]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return root / "results" / "revision" / f"ast-analyzer-latency-{stamp}"


def main():
    parser = argparse.ArgumentParser(description="Generate RPN and measure AST analyzer latency.")
    parser.add_argument(
        "targets",
        nargs="+",
        help="Function targets as path.py or path.py:function_or_Class.method.",
    )
    parser.add_argument("--iterations", type=int, default=1000)
    parser.add_argument("--warmup", type=int, default=20)
    parser.add_argument("--output-dir", default=str(default_output_dir()))
    parser.add_argument("--storage-methods", default="get,put")
    parser.add_argument(
        "--assume",
        action="append",
        default=[],
        help="Assume a simple branch variable value, e.g. --assume placement=native.",
    )
    parser.add_argument("--fail-on-unsupported", action="store_true")
    args = parser.parse_args()

    storage_methods = [item.strip() for item in args.storage_methods.split(",") if item.strip()]
    assumptions = parse_assumptions(args.assume)
    rows = measure_targets(
        args.targets,
        args.iterations,
        args.warmup,
        storage_methods,
        args.fail_on_unsupported,
        assumptions,
    )
    summary = summarize(rows)
    output_dir = Path(args.output_dir)
    write_csv(
        output_dir / "ast_analyzer_latency_records.csv",
        rows,
        ["input", "target", "iteration", "latency_us", "rpn", "params", "unsupported"],
    )
    write_csv(
        output_dir / "ast_analyzer_latency_summary.csv",
        summary,
        ["target", "count", "min_us", "median_us", "p95_us", "mean_us", "max_us"],
    )
    manifest = {
        "targets": args.targets,
        "iterations": args.iterations,
        "warmup": args.warmup,
        "storage_methods": storage_methods,
        "assumptions": assumptions,
        "output_dir": str(output_dir),
    }
    (output_dir / "ast_analyzer_manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    print(json.dumps({"output_dir": str(output_dir), "summary": summary}, indent=2))


if __name__ == "__main__":
    main()
