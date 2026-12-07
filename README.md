# Smart Directory Governance System (SDGS)

Qassim University graduation project. An offline Windows desktop application that
keeps selected folders tidy: it scans them, applies user-defined rules, moves old
or unwanted files to Quarantine or Archive (never deletes them straight away),
lets you restore them, and permanently deletes them only after a retention period.

Pure Python standard library (`sqlite3`, `tkinter`, `threading`, `shutil`). No internet and no extra packages.

## Features

- Monitored folders, with warnings for large folders, removable drives and system paths
- Rules by extension, minimum size, age, folder scope and priority (first match wins)
- Protected files list that no rule can touch
- Quarantine and Archive with one-click restore
- Manual or automatic scan, with all-time and last-scan statistics
- Activity log with search, colors and CSV export

## Run from source

Requires Python 3.10 or newer on Windows.

```
python main.py
```

Options:

```
python main.py --scan
python main.py --data-root C:\path\to\test_data
```

`--scan` runs one scan and exits. `--data-root` keeps data in another folder (useful for testing).

## Run the packaged app

Build once (installs `PyInstaller`):

```
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

Then run `dist\SDGS\SDGS.exe`. Add the word `console` after the script name to keep the black console window for debugging.

## Data location

By default everything (database, Quarantine, Archive) is stored in `C:\Users\<name>\SDGS_Data`,
independent of where the program is. Do not edit files inside this folder by hand.

## Run the tests

```
python -m unittest discover tests
```

## Known limitations

- Manual changes inside `SDGS_Data` are not supported.
- Paths longer than 260 characters are skipped.
- Online-only OneDrive files are skipped.
- Automatic scans run only while the program is open.
- The unsigned `.exe` may trigger a SmartScreen or Defender warning.

## Team

Role 1 database, Role 2 scanner, Role 3 governance engine, Role 4 user interface, Role 5 integration, testing and report.