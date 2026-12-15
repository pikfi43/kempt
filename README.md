# Kempt

**Keep Everything Managed, Planned & Tidy**

English | [Русский](docs/README.ru.md)

Kempt is a Windows app that sorts your Desktop, Downloads, or other folders you choose. **See where each file will go before moving anything.** If you change your mind, use the run history to restore files whose original paths are still free.

[**Download Kempt for Windows**](https://github.com/pikfi43/kempt/releases/latest) · Windows 10/11 · No separate Python installation

## Quick start

1. **Choose a folder.** A small test folder with copies is a good place to start.
2. **Preview.** Click **Check files** to see the proposed destinations and why they were picked. For example, an archive in Downloads can go to `Downloads\Archives`.
3. **Sort.** Click **Start cleanup** and confirm to apply your saved rules.
4. **Undo if needed.** Go to **History**, select the run, and restore files whose original locations are free.

## Download

Download `Kempt-win64.zip` from the [latest release](https://github.com/pikfi43/kempt/releases/latest). The archive (~260 MB) is a standalone Windows bundle: it includes its own Python runtime and the Qt/WebEngine engine, so Python does not need to be installed.

Compare the archive hash with `Kempt-win64.zip.sha256` from the same release:

```powershell
(Get-FileHash .\Kempt-win64.zip -Algorithm SHA256).Hash
```

Unpack the archive and run `Kempt.exe`. Keep the `worker` folder next to it.

## Using the application

1. Open `Kempt.bat` or the Kempt shortcut.
2. In **Folders and rules**, select sources and set subfolder names. An empty destination leaves the category in place. Exclusion masks, such as `work-*` and `*.log`, protect matching files from being moved.
3. Click **Check files** to preview routes. **Start cleanup** recalculates the plan from current files and applies the saved rules after confirmation.
4. For a daily run, enable **Autostart**, select the local Windows time, and click **Save schedule**. The **Check only** mode adds a report to history. The Kempt window can be closed. Windows starts the task when the user is signed in. The option for missed runs lets Windows run a skipped start later.
5. **Stop Kempt** places manual and daily runs on a shared pause. The current file operation finishes before the stop. **Resume Kempt** removes the pause.
6. The **Open at Windows sign-in** switch on the main page controls whether the Kempt window starts after sign-in. Cleanup runs on the daily schedule.

On first start, Kempt proposes the Downloads folder with category subfolders. The daily schedule is pre-filled for 20:00 but disabled until the user turns it on.

By default, Kempt processes top-level files older than 30 minutes. Shortcuts, temporary downloads, and protected files are skipped. If a name conflicts, Kempt compares content and sends an exact copy to the review folder, if one is configured. Different files receive a free name with a number. Unidentified files can also be sent for review. The **History** section allows files from a specific run to be restored if their original locations are free.

In **Downloads**, you can configure document subfolders by topic. Kempt checks the name, title, and beginning of the text of supported documents. It processes new documents and files directly in the shared documents folder. Nested folders stay in place. If the topic is unknown, the document stays in the shared folder.

Document rules can list projects and keywords, for example `ORION: orion, орион`. Documents whose names match go to the folder of that project. If several projects or topics match, the file stays in the shared documents folder. Before cleanup, the preview shows the reason for each proposed move.

In the **For review** section, you can confirm a file's current location, restore it to its original path from the journal, or send it to the Windows Recycle Bin, each with one click. A confirmed file stays in its folder and disappears from the list. A restored file stays in its original location during later cleanups.

## Help

The **Help** section contains a four-step guide:

1. Check folders and rules.
2. Preview the plan in dry-run mode.
3. Run cleanup.
4. Roll back changes if needed.

## Interface language

The interface is available in English (default) and Russian. Change the language in the settings. On the command line, pass `--lang en|ru`, for example:

```powershell
python -m kempt --lang ru run --mode dry-run
```

The selected language is stored as `language` in `personal.toml`.

## Running from source

Requires Windows 10/11 and Python 3.11–3.13.

```powershell
python -m pip install -e ".[gui,dev]"
python -m kempt gui
python -m pytest
```

Personal settings are stored in `%APPDATA%\Kempt\config\personal.toml`. The journal is stored in `%APPDATA%\Kempt\data\journal.db`. For a separate installation, pass `--config-dir` and `--data-dir` to the `gui` and `run` commands.

From the command line:

```powershell
python -m kempt run --mode dry-run
python -m kempt rollback --run <run id>
python -m kempt rollback --since 2026-12-10T18:00
```

`run --mode dry-run` only shows the plan. `rollback --since` takes local time. If the time is more than one day away, the `--force` flag is required. The program architecture is described in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Building for Windows

Install the `kempt[gui]` dependencies and PyInstaller, then run `powershell -ExecutionPolicy Bypass -File packaging/build_release.ps1`. The output is in `dist\Kempt`. The `worker` folder must remain next to `Kempt.exe`. It contains the process that performs cleanup and returns results to the window. If Inno Setup is installed, the script also builds an installer.

## Releases

Pushing a tag that matches `v*` starts a build in GitHub Actions. The build creates `Kempt-win64.zip` and attaches it to a GitHub Release.

## License

Free for personal use. Copying, redistribution, publishing modified versions and selling are not permitted without written permission. See [LICENSE](LICENSE). Versions up to 0.2.0 were released under the MIT License.
