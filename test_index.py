"""Rules that need no network: python3 -m unittest"""
import io, unittest, zipfile
import index
from index import Refused

TOML = b'id = "hats"\napi = 1\nname = "Hats"\nversion = "1.0"\ndescription = "New hats"\n'


def packed(**more):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in ({"hats/mod.toml": TOML, "hats/data/items.json": b"{}"} | more).items():
            archive.writestr(name, data)
    return out.getvalue()


def entry(link="https://example.org/a/hats", **more):
    return {"id": "hats", "name": "Hats", "version": "1.0", "link": link} | more


class Rules(unittest.TestCase):
    def refused(self, part, act, *arguments):
        with self.assertRaises(Refused) as caught:
            act(*arguments)
        self.assertIn(part, str(caught.exception))

    def test_later_files(self):
        for name, level in {"data/items.json": 0, "data/new_characters.json": 6, "data/world_map.json": 2, "graphics/world_map/1.png": 2,
                            "text/nap/language.json": 3, "text/it/strings/names.json": 0}.items():
            self.assertEqual(index.later_level(name), level, name)

    def test_namespace_contracts(self):
        contracts = index.namespace_contracts()
        self.assertEqual(set(contracts), {
            "mod", "new-item", "new-character", "clan-capacity", "authored-recruit", "authored-speaker", "song", "sample", "effect", "instrument",
            "dialogue-line", "sprite-frame", "animation-action", "battle-unit",
            "new-language", "font-slot", "rumor", "event-task", "hd-texture-square",
        })
        self.assertEqual(contracts["rumor"], 2)
        self.assertEqual(contracts["new-item"], 2)
        self.assertEqual(contracts["new-character"], 6)
        self.assertEqual(contracts["new-language"], 3)
        index.check_namespace_requirements({"claims": {"rumors": []}}, 5)
        index.check_namespace_requirements({"requires_assets": {"items": ["base:0601"]}}, 5)
        self.refused("claims", index.check_namespace_requirements, {"claims": {"rumors": []}}, 4)
        self.refused("requires_assets", index.check_namespace_requirements, {"requires_assets": {"items": ["base:0601"]}}, 4)

    def test_added_characters_need_api_six(self):
        battle = b'{"battles":{"0001":{"units":{"01":{"character":"owner:aster"}}}}}'
        for file in ("data/battles.json", "options/level/hard/data/battles.json"):
            files = {"mod.toml": TOML, file: battle}
            self.refused("needs `api = 6`", index.describe, None, list(files), files.__getitem__)
            files["mod.toml"] = TOML.replace(b"api = 1", b"api = 6")
            self.assertEqual(index.describe(None, list(files), files.__getitem__)["api"], 6)

    def test_clan_capacity_is_a_manifest_only_api_seven_mod(self):
        manifest = TOML.replace(b"api = 1", b"api = 7") + b"clan_capacity = 27\n"
        files = {"mod.toml": manifest}
        mod = index.describe("v1.0", list(files), files.__getitem__)
        self.assertEqual((mod["api"], mod["areas"]), (7, ["clans"]))
        files["mod.toml"] = manifest.replace(b"api = 7", b"api = 6")
        self.refused("needs `api = 7`", index.describe, None, list(files), files.__getitem__)
        files["mod.toml"] = manifest.replace(b"capacity = 27", b"capacity = 28")
        self.refused("must be 27", index.describe, None, list(files), files.__getitem__)

    def test_fifty_member_clan_requires_api_eight(self):
        manifest = TOML.replace(b"api = 1", b"api = 8") + b"clan_capacity = 50\n"
        files = {"mod.toml": manifest}
        mod = index.describe("v1.0", list(files), files.__getitem__)
        self.assertEqual((mod["api"], mod["areas"]), (8, ["clans"]))
        files["mod.toml"] = manifest.replace(b"api = 8", b"api = 7")
        self.refused("needs `api = 8`", index.describe, None, list(files), files.__getitem__)

    def test_qualified_recruits_and_speakers_require_their_api(self):
        for file, payload, level in (
            ("data/recruits.json", b'{"lists":{"quin":{"01":{"character":"owner:aster"}}}}', 9),
            ("data/events/0001.json", b'{"event":{"commands":[{"do":"say","unit":"owner:aster"}]}}', 10),
        ):
            for name in (file, f"options/extra/on/{file}"):
                manifest = lambda api: TOML.replace(b"api = 1", f"api = {api}".encode())
                files = {"mod.toml": manifest(level - 1), name: payload}
                self.refused(f"needs `api = {level}`", index.describe, None, list(files), files.__getitem__)
                files["mod.toml"] = manifest(level)
                self.assertEqual(index.describe(None, list(files), files.__getitem__)["api"], level)

    def test_numeric_speaker_and_stock_recruit_keep_older_api(self):
        files = {
            "mod.toml": TOML.replace(b"api = 1", b"api = 2"),
            "data/events/0001.json": b'{"event":{"commands":[{"do":"say","unit":128}]}}',
            "data/recruits.json": b'{"lists":{"quin":{"01":{"character":"quin"}}}}',
        }
        self.assertEqual(index.describe(None, list(files), files.__getitem__)["api"], 2)

    def test_links(self):
        for text, found in {
            "https://github.com/a/b": ("https://github.com/a/b", ""),
            "github.com/a/b.git": ("https://github.com/a/b", ""),
            "https://github.com/a/b/tree/main/mods/x": ("https://github.com/a/b", "main/mods/x"),
            "https://gitlab.com/a/b/c/-/tree/main": ("https://gitlab.com/a/b/c", "main"),
            "https://codeberg.org/a/b/src/branch/main/x": ("https://codeberg.org/a/b", "main/x"),
            "https://example.org/x.zip?a=1": ("https://example.org/x.zip?a=1", None),
        }.items():
            self.assertEqual(index.parse_link(text), found)
        for text in ("http://github.com/a/b", "https://me@github.com/a/b", "https://127.0.0.1/a/b", "https://localhost/a/b", "https://github.com/a", "https://github.com/a/../b", "file:///etc/x.zip", "https://a.b/c/d --upload-pack=x"):
            self.refused("", index.parse_link, text)

    def test_a_zip_is_described_and_kept_without_its_outer_folder(self):
        files = index.open_zip(packed(**{"hats/run.exe": b"x"}))
        found = index.describe(None, list(files), files.__getitem__)
        self.assertEqual((found["id"], found["areas"]), ("hats", ["items"]))
        self.assertEqual(sorted(index.kept(files)), ["data/items.json", "mod.toml"])
        strange = ["../a.json", "/a.json", "a/../b.json", ".git/a.json", "a//b.json", "a\nb.json", "a\\b.json", "x/.a.json", "a.json/"]
        self.assertEqual(index.kept(dict.fromkeys(strange, b"")), {})

    def test_mods_that_the_game_would_refuse_are_refused(self):
        def look(**more):
            files = index.open_zip(packed(**{"hats/" + name: data for name, data in more.items()}))
            index.describe("v1.0", list(files), files.__getitem__)
        look()
        self.refused("ROM", lambda: look(**{"ffta.GBA": b""}))
        self.refused("originals", lambda: look(**{"originals/data/items.json": b"{}"}))
        self.refused("needs `api = 2`", lambda: look(**{"data/world_map.json": b"{}"}))
        self.refused("not valid JSON", lambda: look(**{"data/jobs.json": b"{"}))
        self.refused("highest tag", lambda: look(**{"mod.toml": TOML.replace(b"1.0", b"1.1")}))
        self.refused("lacks `description`", lambda: look(**{"mod.toml": TOML.replace(b"New hats", b"")}))
        self.refused("not a `.zip`", index.open_zip, b"hello")

    def test_nobody_replaces_the_mod_of_another(self):
        found = {"mods": []}
        self.assertEqual(index.put(found, entry(), "ann"), "added")
        self.refused("another mod", index.put, found, entry("https://example.org/b/hats"), "bob")
        self.assertEqual(index.put(found, entry(version="1.1"), "bob"), "updated")
        self.assertEqual((found["mods"][0]["by"], len(found["mods"])), ("ann", 1))
        self.refused("another mod", lambda: index.put(found, entry(), "bob", sent=True))
        self.assertEqual(index.put(found, entry("https://example.org/ann/new"), "ann"), "updated")

    def test_only_the_author_removes_a_mod(self):
        found = {"mods": [entry("https://github.com/Ann/hats", by="bob")]}
        issue = lambda user: {"body": "### Mod\n\nhats", "author": {"login": user}}
        self.assertIsNone(index.remove(found, issue("eve")))
        self.assertIn("no longer", index.remove(found, issue("ann")))
        self.assertEqual(found["mods"], [])

    def test_texts_carry_no_markup(self):
        self.assertEqual(index.plain("a\n# <b>@bob</b> `x` [y](z)"), "a # bbob/b x y(z)")


unittest.main() if __name__ == "__main__" else None
