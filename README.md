# Mods for FFTA DE-ReBuild

**Find mods: [dragonautmk.github.io/ffta-mods](https://dragonautmk.github.io/ffta-mods/)**

Copy the link of a mod there. In the game, open **System > Mods** and choose **Add a mod from the copied link**.

## Add your mod

[**Open the form**](https://github.com/DragonautMk/ffta-mods/issues/new?template=add.yml), then do one of these:

- **Paste the link** of its public repository on GitHub, GitLab, Codeberg or a similar site. New versions appear here within a day.
- **Drop a `.zip`** of the folder of your mod. The index keeps the file. For a new version, send the new `.zip` in the same way.

The mod is checked and listed in a few minutes, and an answer tells you if something has to be corrected. You need a free GitHub account.

Name, description and version come from `mod.toml`. The [guide](https://github.com/DragonautMk/FFTA-DE-ReBuild/blob/main/docs/modding.md) tells how to make a mod.
One repository can hold several mods: send its link once.

**What is refused:** mods that the game would not install, and files with data of the original game, such as ROMs, saves and the
`originals` folder. Nobody can replace the mod of another person.

## Remove a mod

[Use this form](https://github.com/DragonautMk/ffta-mods/issues/new?template=remove.yml) with its `id`. Your own mod is removed by itself.
For the mod of someone else, the maintainer decides.

## How it works

| File | What it is |
|---|---|
| `mods.json` | The list. Only the workflow writes it |
| `config.json` | Levels of the mod API with the release that brought them, cross-mod namespace contracts, files of each area, and `blocked`: ids, links and GitHub names that are refused |
| `index.py` | Checks mods and writes the list. `python3 index.py look <link>` shows what it thinks of a mod. Needs Python 3.11 and Git |
| `site/` | The page |
| `.github/workflows/index.yml` | Runs for each issue and once a day, when it reads every mod again. A mod that cannot be read for seven days is hidden until it can |

Each mod that was sent as a `.zip` has a branch of its own, `mod/<id>`.

**For the maintainer**

- To take out a mod: delete its entry from `mods.json`. To keep it out, also write its `id`, link or author in `blocked`.
- When a release of the game brings a new API level, write its number in `releases` of `config.json`, and its new files in `later_files` and `areas`.

Mods belong to their authors. This project is not connected to Square Enix or Nintendo.
