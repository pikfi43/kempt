import ast
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from kempt.platform import doctor


class MutexContractTests(TestCase):
    def test_never_switch_namespace(self):
        # Inspect the native boundary without importing Win32 on Linux.
        source = Path(doctor.__file__).with_name("win32.py").read_text(encoding="utf-8")
        method = next(node for node in ast.walk(ast.parse(source))
                      if isinstance(node, ast.FunctionDef) and node.name == "acquire_runner_mutex")
        calls = [n for n in ast.walk(method) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr == "CreateMutexW"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(ast.unparse(calls[0].args[2]), "name")
        self.assertFalse(any(isinstance(n, ast.Constant) and isinstance(n.value, str)
                             and n.value.startswith("Local\\") for n in ast.walk(method)))

    def test_doctor_uses_global_probe(self):
        platform = Mock()
        doctor.DoctorSuite(platform).check_mutex_creation()
        name = platform.acquire_runner_mutex.call_args.kwargs["name"]
        self.assertTrue(name.startswith("Global\\"))
        self.assertNotEqual(name, r"Global\Kempt.Run")
