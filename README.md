<img src="assets/mark.png" width="68" alt="">

# MMD Model Switcher

**English** · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [Release notes](RELEASE_NOTES.md)

Swap a model in one or more MikuMikuDance projects while keeping the original model files in place. Pick a specific character in a group scene, or select the projects that should use a new version of a character.

**[Download for Windows x64](https://github.com/flueqel/MMD-Model-Switcher/releases/latest) · Portable EXE · [MIT License](LICENSE)**

Choose the **win-x64.zip** package for the app and guides, or **MMD-Model-Switcher.exe** for the app alone. The executable is unsigned. Checksums are included with each release.

## First swap

1. Save the project in MMD. Extract the Windows ZIP and run `MMD-Model-Switcher.exe`. The executable also runs on its own. No installation, Python or MMD plug-in is required.
2. Choose **Browse PMM…** and check **Model to replace**. The list can include stages and props. You can also drop PMM files and a replacement PMX or PMD onto the EXE icon in Explorer.
3. Choose **Browse model…**. Start with **Automatic** under Effects and **Create copy** under Save mode.
4. Click **Review copies…**. Check the paths and any warnings about motion or effects before confirming. You can still cancel here.
5. Check **Details** and open the result in MMD. If detection fails, use **Locate MMD…** to choose your trusted `MikuMikuDance.exe`. Check the motion, expressions, physics and effect assignments during playback.

By default a copy sits beside the original, for example `Dance__Swap_Outfit.pmm`. A name collision adds `_02`, `_03` and so on. **Output folder…** changes the destination. Keep the models, textures, effects and other assets in place. A project copy still references its resources. Check relative paths when changing folders.

## Batch selection

Click **Batch mode…** or drop several PMMs onto the EXE. **Add files…** accepts multiple projects. **Add folder…** reads only that folder. Click a row or press Space to include or exclude it. Confirm the count, then choose a replacement and review the full list.

A batch swap requires a single matching skeleton with the same bone names in the same order, compatible tracks and a verifiable source model. Ambiguous, missing and incompatible matches are skipped with a reason. Revisit them individually. **Stop** lets the current file finish and keeps completed results.

## Overwrite and recovery

**Save and close every affected project in MMD first.** The tool reads the saved files on disk. An open editor can later save stale data over the new file.

- Select **Overwrite original** and review the source paths before approving **Back up & overwrite**. The model files stay in place.
- Before replacing a project the tool verifies a backup of the original PMM and its matching EMM, if present, under `MMD_Backups/<timestamp>-<id>/` beside that project. It checks inputs again, writes the PMM last and reads the result back. Successful overwrites reset the mode to **Create copy**.
- Each project is independent. On a write error the tool attempts to roll back that project. A power loss, forced exit or concurrent edit may require manual recovery.
- To restore, close the project, keep a separate copy of your current work, then open **Backups** and follow `RESTORE.txt`. Copy the original PMM and any original EMM back together. If there was no EMM, move a newly created EMM aside first.

## Compatibility

| Area | Behavior |
| --- | --- |
| Files | MMD 9.x PMM v2, PMX 2.0/2.1 and PMD 1.0. Save older projects again in MMD first. Keep model paths short and representable in CP932 or GBK. |
| Motion | Matching track layouts preserve the original motion and camera bytes. Single mode can transfer uniquely named bones and morphs and map compatible IK settings. Unmatched tracks may be lost. Review warnings and try a copy first. |
| Effects | The matching EMM is processed when available. **Automatic** can use a matching EMD/FX preset. **Match material names** maps reordered PMX materials by unique names. **Keep material indices** assumes the order is stable. **New model EMD / FX** prefers the replacement's main effects. Check custom MME settings in MMD. |
| Relinking | **Relink in MMD (copy only)** creates a single copy with a deliberately missing model reference. Select the model when MMD prompts you and save the copy. This leaves the existing tracks as they are. |

The tool operates on saved project files. It cannot adjust body proportions, retarget poses geometrically or guarantee identical physics or shading. No models, example projects or MMD installations are bundled. Language and an explicitly chosen MMD path can be saved beside the EXE in `MMD-Model-Switcher.settings.json`. Delete it to reset preferences.

## Run from source and build

Use 64-bit Python with Tk on Windows. The packaged build uses CPython 3.14. The tests create synthetic files in a temporary directory.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe app.py
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build.py
```

The output is `dist/MMD-Model-Switcher.exe`. The Windows workflow runs the tests and builds a downloadable artifact. Runtime and packaging notices are in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).

From a clean Git checkout, use `python build.py --bundle` to include both ZIPs and their SHA-256 checksums. Publishing requires a manual workflow run on `main` with the publish option selected. Pull requests and routine pushes only run tests and builds.
