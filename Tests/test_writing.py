import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Service"))
import language
import writing


class Writing(unittest.IsolatedAsyncioTestCase):
    def test_literal_longest_and_boundary(self):
        rules = {"data": "x", "data bricks": "Databricks", "x": "y", "c++": "$cpp"}
        self.assertEqual(writing.replace("到DATA BRICKS看dataset, data C++", rules), "到Databricks看dataset, x $cpp")
        self.assertEqual(writing.replace("a " * 200, {"a": "x" * 4000}), "a " * 200)
        self.assertFalse(writing.profile({"version": 2, "rules": []}))
        self.assertFalse(writing.profile({"version": 1, "rules": [{"kind":"unknown"}]}))

    def test_layout(self):
        self.assertEqual(writing.layout("首先看数据，然后做测试，最后发布。", {"lists": True}),
                         "1. 看数据\n2. 做测试\n3. 发布。")
        self.assertEqual(writing.layout("Hello. Meanwhile, wait.", {"paragraphs": True}), "Hello.\n\nMeanwhile, wait.")
        self.assertEqual(writing.layout("首先看数据。", {"lists": True}), "首先看数据。")

    def test_code_and_files(self):
        p = {"project": {"player dot py":"Player.py"}}
        self.assertEqual(writing.coding("snake case Player ID", p), "player_id")
        self.assertEqual(writing.coding("camel case Player ID", p), "playerId")
        self.assertEqual(writing.coding("select star from users", p), "SELECT * FROM users")
        self.assertEqual(writing.coding("player dot py", p), "Player.py")

    async def test_glossary_modes_and_failure(self):
        rules = [dict(kind=k, key=a, value=b) for k,a,b in [
            ("mode","Brief","Use short sentences"), ("app","Slack","Brief"),
            ("glossary","皇室战争","Clash Royale"), ("replace","Data Bricks","Databricks")]]
        cfg = {"writing": {"version":1,"rules":rules}, "provider":"openai",
               "base_url":"http://127.0.0.1:49362/v1","model":"local-qwen3"}
        calls = []
        async def infer(body):
            calls.append(body["messages"])
            raise OSError()
        async def run(raw, mode):
            return await language.polish(raw,mode,{"app":"Slack"},[],cfg,{},"",local_infer=infer)
        self.assertEqual((await run("皇室战争","translate"))[0], "皇室战争")
        self.assertEqual(json.loads(calls[0][1]["content"])["raw"], "Clash Royale")
        self.assertEqual((await run("Data Bricks","dictate"))[0], "Databricks")
        self.assertIn("Use short sentences",calls[-1][0]["content"])
