#!/usr/bin/env python3
"""Keeps mods.json. It adds mods from issues and reads all of them again. README.md explains it.

    index.py run            in the workflow: handle the open issues, and maybe read every mod again
    index.py look <link>    only show what the index would say about a link

Everything that comes from issues and mods is untrusted: it is never executed or put in a shell.
"""
import fnmatch
import contextlib, datetime, io, json, os, re, signal, subprocess, sys, tempfile, tomllib, traceback, urllib.request, zipfile
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "config.json").read_text())
INDEX = HERE / "mods.json"
TODAY = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "DragonautMk/ffta-mods")
OWNER = REPOSITORY.split("/")[0]

KINDS = (".json", ".png", ".wav", ".mid", ".sf2", ".toml", ".md", ".txt")  # What the game installs.
FIELDS = {"id", "api", "name", "version", "author", "description", "game", "requires", "after", "incompatible", "changes", "source", "options", "claims", "requires_assets", "clan_capacity"}
TWO_NAMES = {"github.com", "codeberg.org", "gitea.com", "bitbucket.org"}
MAX_ZIP, MAX_CONTENT, MAX_FILES, MAX_MODS = 64 << 20, 512 << 20, 50_000, 20


class Refused(Exception):
    """Why a mod cannot be listed, in words for its author."""


@contextlib.contextmanager
def deadline(seconds):
    """One slow or hostile mod must not hold up the others."""
    def stop(*_):
        raise Refused("Reading the mod took too long.")
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)


# ---- Links, with the same rules as the game ----

def parse_link(text):
    """(repository address, branch/tag and folder) or (address of a .zip, None)"""
    text = text.strip()
    if not re.fullmatch(r"[!-~]{1,500}", text) or re.search(r"[\"'\\<>`{}]", text):
        raise Refused("That is not a link.")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    host = parts.netloc.lower().removeprefix("www.")
    if parts.scheme != "https" or "@" in host or "." not in host or ":" in host or re.fullmatch(r"[\d.]+", host):
        raise Refused("The link must begin with `https://` and be public.")
    if parts.path.lower().endswith(".zip"):
        return text, None
    names = [name for name in parts.path.split("/") if name]
    if any(name in (".", "..") for name in names):
        raise Refused("That is not a link.")
    pages = {"-", "tree", "src", "releases", "tags", "branch", "blob", "commit", "commits"}
    end = 2 if host in TWO_NAMES else next((at for at, name in enumerate(names) if at >= 2 and name in pages), len(names))
    if len(names) < 2:
        raise Refused("Use the link of a repository, such as `https://github.com/you/your-mod`, or of a `.zip` file.")
    url = f"https://{host}/" + "/".join(names[:end]).removesuffix(".git")
    rest = names[end:]
    rest = rest[1:] if rest[:1] == ["-"] else rest
    if rest in ([], ["releases"], ["releases", "latest"], ["tags"]):
        return url, ""
    for start in (["releases", "tag"], ["src", "branch"], ["src", "tag"], ["tree"], ["src"], ["releases"]):
        if rest[:len(start)] == start and len(rest) > len(start):
            return url, "/".join(rest[len(start):])
    raise Refused("Use the link of the main page of the repository, or of the folder of the mod in it.")


def folder_link(url, name):
    """The page of a folder: it works for people and in the game."""
    host = urlsplit(url).netloc
    middle = "-/tree" if "gitlab" in host else "src/branch" if host in ("codeberg.org", "gitea.com") else "src" if host == "bitbucket.org" else "tree"
    return f"{url}/{middle}/{name}"


def numbers(version):
    """As the game compares versions; None when it cannot."""
    text = version.removeprefix("v")
    if not re.fullmatch(r"\d{1,18}(\.\d{1,18})*", text, re.ASCII):
        return None
    found = [int(part) for part in text.split(".")]
    while found and found[-1] == 0:
        found.pop()
    return found


# ---- What a link holds ----

def git(place, *arguments):
    environment = {"PATH": os.environ["PATH"], "HOME": place, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "https", "LC_ALL": "C"}
    try:
        done = subprocess.run(["git", "-C", place, *arguments], env=environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise Refused("The repository took too long to answer.")
    if done.returncode:
        raise Refused("No public repository answers at this link.")
    return done.stdout


def read_repository(url, wanted):
    """Yields (link, tag, file names, reader) for every mod in the version that the game would install."""
    with tempfile.TemporaryDirectory() as place:
        git(place, "init", "-q", "--bare")
        main, branches, tags = None, set(), set()
        for line in git(place, "ls-remote", "--symref", "--", url + ".git").decode(errors="replace").splitlines():
            value, _, name = line.partition("\t")
            if name == "HEAD" and value.startswith("ref: refs/heads/"):
                main = value.removeprefix("ref: refs/heads/")
            elif name.startswith("refs/heads/"):
                branches.add(name.removeprefix("refs/heads/"))
            elif name.startswith("refs/tags/"):
                tags.add(name.removeprefix("refs/tags/").removesuffix("^{}"))
        folder, tag = "", None
        if wanted:
            fits = lambda name: wanted == name or wanted.startswith(name + "/")
            branch = max(filter(fits, branches), key=len, default=None)
            tag = None if branch else max(filter(fits, tags), key=len, default=None)
            if not (branch or tag):
                raise Refused(f"The repository has no branch or tag for `{plain(wanted)}`.")
            folder = wanted[len(branch or tag):].strip("/")
        else:
            branch = main
            tag = max((name for name in tags if numbers(name) is not None), key=numbers, default=None)
        if not (tag or branch):
            raise Refused("The repository is empty.")
        git(place, "fetch", "-q", "--depth", "1", "--filter=blob:limit=2m", "--", url + ".git", f"refs/tags/{tag}" if tag else f"refs/heads/{branch}")
        names = []
        for line in git(place, "ls-tree", "-r", "-z", "FETCH_HEAD").split(b"\0"):
            kind, _, name = line.partition(b"\t")
            if kind.startswith(b"100"):
                names.append(name.decode(errors="replace"))
        read = lambda name: git(place, "cat-file", "blob", f"FETCH_HEAD:{name}")
        if len(names) > MAX_FILES:
            raise Refused("The repository holds too many files.")
        folders = find_mods(names, folder)
        if tag and not wanted and len(folders) > 1 and main:
            # A tag counts for the whole repository; the mods in it are followed on the main branch.
            yield from read_repository(url, main)
            return
        for found in folders:
            base = f"{found}/" if found else ""
            link = url if found == folder and not wanted else folder_link(url, f"{tag or branch}/{found}".rstrip("/"))
            inside = [name[len(base):] for name in names if name.startswith(base)]
            yield link, tag if len(folders) == 1 else None, inside, lambda name, base=base: read(base + name)


def find_mods(names, folder=""):
    base = f"{folder}/" if folder else ""
    if base + "mod.toml" in names:
        return [folder]
    found = [name.removesuffix("/mod.toml") for name in names if name.startswith(base) and name.endswith("/mod.toml") and name[len(base):].count("/") <= 2]
    if not found:
        raise Refused("There is no `mod.toml` in it, so the game would not see a mod. `recomp mods new <id>` writes one.")
    if len(found) > MAX_MODS:
        raise Refused(f"It holds more than {MAX_MODS} mods.")
    return sorted(found)


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "ffta-mods"})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            if urlsplit(answer.url).scheme != "https":
                raise Refused("The link must begin with `https://`.")
            data = answer.read(MAX_ZIP + 1)
    except OSError:
        raise Refused("The file cannot be downloaded from this link.")
    if len(data) > MAX_ZIP:
        raise Refused(f"The file is larger than {MAX_ZIP >> 20} MiB. Put the mod in a repository instead.")
    return data


def open_zip(data):
    """The files of the one mod in a .zip, without the folder around them."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        entries = {entry.filename: entry for entry in archive.infolist() if not entry.is_dir()}
        if len(entries) > MAX_FILES or sum(entry.file_size for entry in entries.values()) > MAX_CONTENT:
            raise Refused("The content of the file is too large.")
        folders = find_mods(list(entries))
        if len(folders) > 1:
            raise Refused("The file holds several mods. Send one file for each.")
        base = f"{folders[0]}/" if folders[0] else ""
        return {name[len(base):]: archive.read(entry) for name, entry in entries.items() if name.startswith(base)}
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, ValueError, OSError):
        raise Refused("The file is not a `.zip` that can be opened.")


def kept(files):
    """Only what the game would install, with names that are safe everywhere."""
    part = r"(?!\.)[A-Za-z0-9._ +()-]*[A-Za-z0-9_+()-]"
    good = lambda name: (name.endswith(KINDS) or name in ("LICENSE", "COPYING")) and re.fullmatch(f"{part}(/{part})*", name) and len(name) <= 200
    return {name: data for name, data in files.items() if good(name)}


# ---- What a mod says about itself ----

def plain(text, limit=300):
    """Text for a comment or the page: one line, nobody is notified, no markup."""
    text = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())
    text = re.sub(r"[`\[\]<>@]", "", text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def later_level(name):
    """The API level that a file needs: a name, a folder that ends with `/`, or a pattern with `*`."""
    fits = lambda key: name == key or key.endswith("/") and name.startswith(key) or "*" in key and fnmatch.fnmatchcase(name, key)
    return max((level for key, level in CONFIG["later_files"].items() if fits(key)), default=0)

def namespace_contracts():
    found = {}
    for namespace in CONFIG.get("namespaces", []):
        name = namespace.get("id")
        introduced = namespace.get("introduced_api")
        if not isinstance(name, str) or type(introduced) is not int or introduced < 1 or str(introduced) not in CONFIG["releases"]:
            raise Refused("The mod index has an invalid namespace contract.")
        if name in found:
            raise Refused(f"The mod index repeats namespace `{plain(name)}`.")
        found[name] = introduced
    return found

def check_namespace_requirements(manifest, api):
    contracts = namespace_contracts()
    if manifest.get("claims") is not None:
        if api < 5:
            raise Refused("`claims` needs `api = 5` or later.")
        if contracts.get("rumor") is None or api < contracts["rumor"]:
            raise Refused("The rumor namespace contract is missing or newer than this mod.")
    requirements = manifest.get("requires_assets")
    if requirements is not None:
        if api < 5:
            raise Refused("`requires_assets` needs `api = 5` or later.")
        names = {"rumors": "rumor", "items": "new-item", "dialogue": "dialogue-line", "sprite_frames": "sprite-frame", "battle_units": "battle-unit"}
        for field, namespace in names.items():
            if requirements.get(field):
                if contracts.get(namespace) is None or api < contracts[namespace]:
                    raise Refused(f"The `{namespace}` namespace contract is missing or newer than this mod.")

def has_added_character_reference(data):
    def values(value):
        return value.values() if isinstance(value, dict) else ()

    return any(
        isinstance(unit.get("character"), str)
        for battle in values(data.get("battles") if isinstance(data, dict) else None)
        for unit in values(battle.get("units") if isinstance(battle, dict) else None)
        if isinstance(unit, dict)
    )

def qualified_character_namespace(filename, data):
    if not isinstance(data, dict):
        return None

    def values(value):
        return value.values() if isinstance(value, dict) else ()

    def qualified(value):
        return isinstance(value, str) and ":" in value

    if filename == "data/recruits.json":
        if any(qualified(row.get("character"))
               for candidates in values(data.get("lists"))
               for row in values(candidates) if isinstance(row, dict)):
            return "authored-recruit"
    if re.fullmatch(r"data/events/[0-9]{4}\.json", filename):
        event = data.get("event")
        commands = event.get("commands") if isinstance(event, dict) else None
        if isinstance(commands, list) and any(
            isinstance(command, dict) and command.get("do") == "say" and qualified(command.get("unit"))
            for command in commands
        ):
            return "authored-speaker"
    return None

def describe(tag, names, read):
    for name in names:
        if name.lower().endswith((".gba", ".sav", ".srm", ".ffstate", ".ffpack")) or name.startswith("originals/"):
            raise Refused(f"It contains `{plain(name)}`. Leave out the ROM, saves, packs and the `originals` folder: they hold the game's own data.")
    try:
        manifest = tomllib.loads(read("mod.toml").decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError) as error:
        raise Refused(f"`mod.toml` cannot be read: {plain(error)}")
    text = lambda field: manifest.get(field) if isinstance(manifest.get(field), str) and manifest[field].strip() else None
    missing = [f"`{field}`" for field in ("id", "name", "version", "description") if not text(field)]
    missing += ["`api`"] if type(manifest.get("api")) is not int else []
    if missing:
        raise Refused(f"`mod.toml` lacks {', '.join(missing)}.")
    unknown = sorted(set(manifest) - FIELDS)
    if unknown:
        raise Refused(f"`mod.toml` has the unknown field `{plain(unknown[0])}`.")
    api, version = manifest["api"], manifest["version"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", manifest["id"]):
        raise Refused("`id` may contain only a-z, 0-9, - and _, and begins with a letter or a digit.")
    if numbers(version) is None or version.startswith("v") or version.count(".") > 3:
        raise Refused("`version` must be one to four numbers with dots, like `1.2`.")
    if tag and numbers(tag) is not None and numbers(tag) != numbers(version):
        raise Refused(f"The highest tag is `{plain(tag)}`, but `mod.toml` says version `{version}`. The game refuses that: make them equal.")
    if str(api) not in CONFIG["releases"]:
        raise Refused(f"`api = {api}` is not a level that this index knows. It knows {', '.join(CONFIG['releases'])}.")
    check_namespace_requirements(manifest, api)
    if manifest.get("game", "eur") != "eur":
        raise Refused('`game` must be `"eur"`.')

    # The files of a choice count as files of the mod.
    files = {re.sub(r"^options/[^/]+/[^/]+/", "", name) for name in names}
    areas = set()
    if "clan_capacity" in manifest:
        capacity = manifest["clan_capacity"]
        level = namespace_contracts()["clan-capacity"]
        if api < level:
            raise Refused(f"`clan_capacity` needs `api = {level}` in `mod.toml`.")
        if type(capacity) is not int or capacity not in (27, 50):
            raise Refused("`clan_capacity` must be 27 or 50.")
        if capacity == 50 and api < 8:
            raise Refused("`clan_capacity = 50` needs `api = 8` in `mod.toml`.")
        areas.add("clans")
    for name in files:
        fits = [(len(start), area) for area, starts in CONFIG["areas"].items() for start in starts if name.startswith(start)]
        if fits:
            areas.add(max(fits)[1])
        level = later_level(name)
        if level > api:
            raise Refused(f"`{name}` needs `api = {level}` in `mod.toml`.")
    if not areas:
        raise Refused("It has no files that change the game. They must be beside `mod.toml`, such as `data/items.json`.")
    for name in names:
        if name.endswith(".json"):
            try:
                data = json.loads(read(name))
            except (ValueError, RecursionError) as error:
                raise Refused(f"`{plain(name)}` is not valid JSON: {plain(error)}")
            filename = re.sub(r"^options/[^/]+/[^/]+/", "", name)
            if filename == "data/battles.json" and has_added_character_reference(data):
                level = namespace_contracts()["new-character"]
                if api < level:
                    raise Refused(f"`{plain(name)}` needs `api = {level}` for added character references.")

            namespace = qualified_character_namespace(filename, data)
            if namespace:
                level = namespace_contracts()[namespace]
                if api < level:
                    raise Refused(f"`{plain(name)}` needs `api = {level}` for qualified character references.")

    needs = manifest.get("requires", [])
    needs = [need.get("mod", "") if isinstance(need, dict) else need for need in needs] if isinstance(needs, list) else []
    return {
        "id": manifest["id"], "name": plain(manifest["name"], 60), "version": version, "author": plain(text("author") or "", 60),
        "description": plain(manifest["description"]), "areas": sorted(areas), "api": api, "needs": [plain(need, 80) for need in needs[:20]],
    }


def look(link):
    """Every mod behind a link, as entries of the index."""
    url, wanted = parse_link(link)
    if wanted is None:
        files = open_zip(download(url))
        return [describe(None, list(files), files.__getitem__) | {"link": url}]
    found = []
    for link, tag, names, read in read_repository(url, wanted):
        entry = describe(tag, names, read) | {"link": link}
        if not is_kept_here(link):
            entry["author"] = entry["author"] or plain(urlsplit(url).path.split("/")[1], 60)
        found.append(entry)
    return found


# ---- The index ----

def is_kept_here(link):
    return link.lower().startswith(f"https://github.com/{REPOSITORY}/tree/mod/".lower())


def same(a, b):
    return a.lower().rstrip("/") == b.lower().rstrip("/")


def is_blocked(*words):
    return any(same(word, blocked) for word in words for blocked in CONFIG["blocked"])


def put(index, entry, user, sent=False):
    """Add an entry or replace the one that the same person or link brought. The files that were sent here belong to who sent them."""
    if is_blocked(entry["id"], entry["link"], user):
        raise Refused("This mod cannot be listed here. Ask the maintainer of the index.")
    old = next((old for old in index["mods"] if old["id"] == entry["id"]), None)
    if old and not (same(old["link"], entry["link"]) and not sent or old["by"] == user or user == OWNER):
        raise Refused(f"The index already has another mod with the id `{entry['id']}`: {old['link']}. Choose another `id`.")
    unchanged = old and old["version"] == entry["version"]
    entry |= {"by": old["by"] if old else user, "added": old["added"] if old else TODAY, "updated": old["updated"] if unchanged else TODAY}
    index["mods"] = sorted([other for other in index["mods"] if other is not old] + [entry], key=lambda entry: entry["id"])
    return "updated" if old else "added"


def add(index, issue):
    body, user = issue["body"] or "", issue["author"]["login"]
    # Dropped files become [name.zip](https://github.com/user-attachments/files/...).
    links = list(dict.fromkeys(re.findall(r"https://[^\s)\]>\"'`]+", body)))
    if not links:
        bare = re.findall(r"(?m)^\s*((?:[\w-]+\.)+[a-z]+/[^\s]+)\s*$", body)
        links = ["https://" + link for link in bare]
    if not links:
        raise Refused("There is no link and no file. Paste the link of your mod, or drop its `.zip` there.")
    if len(links) > 5:
        raise Refused("Send at most five links at a time.")
    ready = []
    for link in links:
        if link.startswith("https://github.com/user-attachments/files/"):
            files = open_zip(download(link))
            entry = describe(None, list(files), files.__getitem__)
            # A branch for each mod: the game finds the next version there and downloads nothing else.
            entry |= {"link": f"https://github.com/{REPOSITORY}/tree/mod/{entry['id']}", "author": entry["author"] or user}
            ready.append((entry, kept(files)))
        else:
            ready += [(entry, None) for entry in look(link)]
    lines, trial = [], {"mods": list(index["mods"])}
    for entry, data in ready:
        lines.append(f"- **{entry['name']}** {entry['version']} is {put(trial, entry, user, data is not None)}. Link for the game: {entry['link']}")
    for entry, data in ready:
        if data is not None:
            keep(entry, data)
    index["mods"] = trial["mods"]
    news = "To publish a new version, send the new `.zip` in the same way." if any(data is not None for _, data in ready) else "New versions appear here by themselves within a day."
    return "\n".join(lines + ["", f"It will be on the [page]({page()}) in a few minutes. {news}"])


def remove(index, issue):
    """Returns None when a person has to decide."""
    user = issue["author"]["login"]
    words = set(re.findall(r"[a-z0-9][a-z0-9_-]*", issue["body"] or ""))
    named = [entry for entry in index["mods"] if entry["id"] in words]
    may = lambda entry: user in (entry["by"], OWNER) or entry["link"].lower().startswith(f"https://github.com/{user.lower()}/")
    if len(named) != 1 or not may(named[0]):
        return None
    index["mods"].remove(named[0])
    if is_kept_here(named[0]["link"]):
        here("push", "-q", "origin", f":refs/heads/mod/{named[0]['id']}")
    return f"**{named[0]['name']}** is no longer in the index."


def refresh(index):
    for entry in list(index["mods"]):
        try:
            with deadline(240):
                found = next((new for new in look(entry["link"]) if new["id"] == entry["id"]), None)
            if not found:
                raise Refused("The mod is no longer there.")
            found["link"] = entry["link"]
            found["author"] = found["author"] or entry["author"]
            put(index, found, entry["by"])
        except Exception as error:
            # The page hides it after some days; a site that is down for an hour does not matter.
            entry.setdefault("missing_since", TODAY)
            print(f"{entry['id']}: {error}")


# ---- GitHub ----

def gh(*arguments, fails=False):
    done = subprocess.run(["gh", *arguments, "--repo", REPOSITORY], capture_output=True, text=True)
    if done.returncode and not fails:
        raise RuntimeError(f"gh {arguments[0]} {arguments[1]}: {done.stderr.strip()}")
    return done.stdout


def page():
    return f"https://{OWNER.lower()}.github.io/{REPOSITORY.split('/')[1]}/"


def here(*arguments, **environment):
    """Git in the copy of this repository."""
    return subprocess.run(["git", "-C", str(HERE), *arguments], env=os.environ | environment, check=True, capture_output=True, text=True).stdout.strip()


def keep(entry, files):
    """Put the files of a mod that was sent as a .zip in a branch of its own."""
    branch = f"refs/heads/mod/{entry['id']}"
    with tempfile.TemporaryDirectory() as place:
        for name, data in files.items():
            path = Path(place) / "files" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        apart = {"GIT_INDEX_FILE": f"{place}/index", "GIT_WORK_TREE": f"{place}/files", "GIT_DIR": str(HERE / ".git")}
        here("-c", "core.autocrlf=false", "add", "--force", "--all", f"{place}/files", **apart)
        tree = here("write-tree", **apart)
    parents = []
    if here("ls-remote", "origin", branch):
        here("fetch", "-q", "--depth", "1", "origin", branch)
        if here("rev-parse", "FETCH_HEAD^{tree}") == tree:
            return
        parents = ["-p", here("rev-parse", "FETCH_HEAD")]
    commit = here("commit-tree", tree, *parents, "-m", f"{entry['name']} {entry['version']}")
    here("push", "-q", "origin", f"{commit}:{branch}")


def run():
    index = json.loads(INDEX.read_text())
    before = json.dumps(index["mods"])
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    edited = os.environ.get("ISSUE_NUMBER", "")
    if event in ("schedule", "workflow_dispatch"):
        refresh(index)
    answers = []
    # All open issues, not only the one of this run: GitHub drops runs when many wait.
    for issue in json.loads(gh("issue", "list", "--state", "open", "--limit", "100", "--json", "number,body,author,labels")):
        labels = {label["name"] for label in issue["labels"]}
        if "waiting" in labels and str(issue["number"]) != edited:
            continue
        try:
            if "add" in labels:
                with deadline(240):
                    text = add(index, issue)
                answers.append((issue, text, True))
            elif "remove" in labels:
                text = remove(index, issue)
                answers.append((issue, text or "Thank you. The maintainer of the index will look at this.", bool(text)))
        except Refused as error:
            answers.append((issue, f"This mod cannot be added yet.\n\n{error}\n\nCorrect it, then edit the text of this issue, even by one space: it is checked again.", False))
        except Exception:
            traceback.print_exc()
            answers.append((issue, "The index could not read this, and the fault may be its own. The maintainer will look at it.", False))
    changed = json.dumps(index["mods"]) != before
    # A commit now and then also keeps GitHub from switching the daily check off.
    if changed or not index["checked"] or (datetime.date.fromisoformat(TODAY) - datetime.date.fromisoformat(index["checked"])).days >= 30:
        index["checked"] = TODAY
        INDEX.write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n")
        for command in (["add", "mods.json"], ["commit", "-q", "-m", "Update the index"], ["push", "-q"]):
            subprocess.run(["git", *command], check=True)
    # Authors are told only after the index is saved.
    for issue, text, done in answers:
        number = str(issue["number"])
        gh("issue", "comment", number, "--body", text)
        gh("issue", "close", number) if done else gh("issue", "edit", number, "--add-label", "waiting")


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "look":
        try:
            print(json.dumps(look(sys.argv[2]), indent=2, ensure_ascii=False))
        except Refused as error:
            sys.exit(str(error))
    else:
        sys.exit(__doc__)
