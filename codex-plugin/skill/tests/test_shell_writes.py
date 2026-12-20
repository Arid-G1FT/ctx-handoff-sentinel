"""Shell write attribution against temporary files."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from shell_writes import collect


class ShellWritesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)
        self.workdir = self.cwd / "子目录"
        self.workdir.mkdir()
        self.file = self.workdir / "中文 路径.txt"
        self.file.touch()
        self.success = "Chunk ID: abc123\nWall time: 0.2 seconds\nProcess exited with code 0\nOutput:\n"

    def assertCollect(self, command, expected, uncertain=False, *, response=None):
        self.assertEqual(
            collect({"cmd": command, "workdir": self.workdir.name},
                    self.success if response is None else response, str(self.cwd)),
            (expected, uncertain),
        )

    def test_powershell_writes_with_quoted_paths(self):
        for command in (
            "Set-Content -LiteralPath '中文 路径.txt' -Value 'a | > ; b'",
            'ADD-CONTENT -Path "中文 路径.txt" -Value $text',
            "'some text' | Out-File -FilePath '中文 路径.txt' -Append",
            "Write-Output 'some text' | Out-File -Path '中文 路径.txt' -Encoding utf8",
            "Out-File -LiteralPath '中文 路径.txt' -InputObject 'example'",
            "Out-File -LiteralPath '中文 路径.txt'",
            "Set-Content -LiteralPath '中文 路径.txt' 'positional value'",
            "Set-Content -LiteralPath '中文 路径.txt' -Value $text -ErrorAction Stop",
        ):
            with self.subTest(command=command):
                self.assertCollect(command, [str(self.file)])

    def test_redirection_comments_and_response_formats(self):
        command = "printf '%s' 'a > b' >> '中文 路径.txt' # > nowhere.txt"
        for response in ({"exit_code": 0}, '{"exit_code": 0}', "Exit code: 0\nOutput:\n", self.success):
            with self.subTest(response=response):
                self.assertCollect(command, [str(self.file)], response=response)
        self.assertEqual(
            collect(json.dumps({"command": f"echo test > '{self.file}'"}),
                    {"success": True}, str(self.cwd)),
            ([str(self.file)], False),
        )

    def test_python_inline_and_here_string(self):
        for command in (
            """python -c "from pathlib import Path; Path('中文 路径.txt').write_text('x')" """,
            """& 'C:\\Program Files\\Python\\PYTHON.EXE' -B -c "open('中文 路径.txt', 'w')" """,
            """@'\nimport pathlib\npathlib.Path("中文 路径.txt").write_bytes(b"new")\n'@ | python -""",
            """@'\nwith open("中文 路径.txt", "w", encoding="utf-8") as file:\n    file.write("new")\n'@ | python3 -""",
        ):
            with self.subTest(command=command):
                self.assertCollect(command, [str(self.file)])

    def test_readers_and_displayed_commands_are_not_writes(self):
        for command in (
            "Get-Content '中文 路径.txt'",
            "git status --short",
            "python --version",
            "python -B script.py",
            "python -m unittest discover -s skill/tests",
            "git status; python -B script.py",
            """Write-Output "Set-Content -LiteralPath '中文 路径.txt' -Value 'new'" """,
            """printf '%s' "> '中文 路径.txt'" """,
            "echo text # Set-Content -LiteralPath '中文 路径.txt'",
            "echo text \\> '中文 路径.txt'",
            "echo text `> '中文 路径.txt'",
            "# Set-Content -LiteralPath '中文 路径.txt'",
            """python -c "print('open(123, 456)')" """,
            """python -c "from pathlib import Path; Path('中文 路径.txt').read_text()" """,
            """python -c "open('中文 路径.txt', 'r')" """,
            "Get-Content '中文 路径.txt' > $null",
            "echo test 2>&1",
            "Set-Content -LiteralPath '中文 路径.txt' -Value new -WhatIf",
        ):
            with self.subTest(command=command):
                self.assertCollect(command, [])

    def test_no_attribution_for_ambiguous_or_unverified_writes(self):
        for command in (
            "Set-Content -LiteralPath $target -Value new",
            'Set-Content -LiteralPath "$name" -Value new',
            "Set-Content -Path '*.txt' -Value new",
            "Set-Content -LiteralPath '中文 路径.txt','else.txt' -Value new",
            "Set-Content -LiteralPath '中文 路径.txt' -Value new -ErrorAction SilentlyContinue",
            """Set-Content -LiteralPath '中文 路径.txt' -Value "$(Set-Location ..; 'new')" """,
            "Out-File -NoClobber -FilePath '中文 路径.txt' -InputObject new",
            "Set-Content -LiteralPath 'missing.txt' -Value new",
            "cd ..; echo new > '中文 路径.txt'",
            "false && echo new > '中文 路径.txt'",
            "if ($false) { Set-Content -LiteralPath '中文 路径.txt' -Value new }",
            "Write-Output new > '中文 路径.txt' > 'other.txt'",
            """python -c "from pathlib import Path; p='中文 路径.txt'; Path(p).write_text('x')" """,
            """python -c "from pathlib import Path; import os; os.chdir('other'); Path('中文 路径.txt').write_text('x')" """,
            """python -c "from pathlib import Path; False and Path('中文 路径.txt').write_text('x')" """,
            """python -c "from pathlib import Path as open; open('中文 路径.txt', 'w')" """,
            "echo " + "x" * (256 * 1024) + " > '中文 路径.txt'",
        ):
            with self.subTest(command=command):
                self.assertCollect(command, [], True)

        for response in (
            {"exit_code": 1},
            {"exit_code": 0, "isError": True},
            {"exit_code": 0, "stderr": "Permission denied"},
            {"exit_code": False},
            {"output": "Exit code: 0"},
            "Wall time: 0.2 seconds\nProcess running with session ID 3\nOutput:",
            "Exit code: 1\nOutput:\nExit code: 0",
            "Output:\nExit code: 0",
            "ok",
        ):
            with self.subTest(response=response):
                self.assertCollect("echo test > '中文 路径.txt'", [], True, response=response)

        for response in (
            {"exit_code": 0, "output": "Set-Content: Access to the path is denied."},
            self.success + "\x1b[31;1mSet-Content: Access to the path is denied.\x1b[0m",
            self.success + "Set-Content : Access to the path is denied.",
        ):
            with self.subTest(response=response):
                self.assertCollect("Set-Content -LiteralPath '中文 路径.txt' -Value new",
                                   [], True, response=response)


if __name__ == "__main__":
    unittest.main()
