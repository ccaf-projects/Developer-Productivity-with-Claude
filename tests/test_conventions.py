import json
from pathlib import Path

from devagent.tools import detect_conventions


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return root


def test_python_conventions(tmp_path: Path):
    _write(tmp_path, {
        "pyproject.toml": "[tool.ruff]\nline-length = 100\n\n[tool.pytest.ini_options]\n",
        "tests/conftest.py": "",
        "tests/test_orders.py": "def test_x():\n    assert True\n",
        "shop/order_service.py": "class A:\n    def f(self):\n        if x:\n            pass\n",
        "shop/payment_gateway.py": "def g():\n    return 1\n",
        ".pre-commit-config.yaml": "repos: []\n",
    })
    c = detect_conventions(tmp_path)
    assert "pytest" in c["test_frameworks"]
    assert {"ruff", "pre-commit"} <= set(c["linters_formatters"])
    py = c["languages"]["Python"]
    assert py["file_naming"] == "snake_case"
    assert py["indent"] == "4 spaces"
    assert py["test_file_pattern"] == "test_*.py"
    assert py["test_layout"] == "separate test directory"


def test_typescript_conventions(tmp_path: Path):
    _write(tmp_path, {
        "package.json": json.dumps({"devDependencies": {"jest": "^29", "prettier": "^3", "eslint": "^9"}}),
        ".prettierrc": "{}",
        "src/userService.ts": "export function a() {\n  if (x) {\n    return 1;\n  }\n}\n",
        "src/orderRepository.ts": "export const b = () => {\n  return 2;\n};\n",
        "src/userService.test.ts": "test('a', () => {\n  expect(1).toBe(1);\n});\n",
    })
    c = detect_conventions(tmp_path)
    assert "jest" in c["test_frameworks"]
    assert {"prettier", "eslint"} <= set(c["linters_formatters"])
    ts = c["languages"]["TypeScript"]
    assert ts["file_naming"] == "camelCase"
    assert ts["indent"] == "2 spaces"
    assert ts["test_file_pattern"] == "*.test.ts"
    assert ts["test_layout"] == "next to source"


def test_go_conventions(tmp_path: Path):
    _write(tmp_path, {
        "go.mod": "module x\n",
        "server/handler.go": "package server\n\nfunc H() {\n\tif true {\n\t\treturn\n\t}\n}\n",
        "server/handler_test.go": "package server\n",
    })
    c = detect_conventions(tmp_path)
    assert "go test" in c["test_frameworks"] and "gofmt" in c["linters_formatters"]
    assert c["languages"]["Go"]["indent"] == "tabs"
    assert c["languages"]["Go"]["test_file_pattern"] == "*_test.go"
