# Changelog

## 0.3.1

- History from an earlier version is shown right after updating, without waiting for the first cleanup.

## 0.3.0

### Cleanup does what the preview showed

- **Start cleanup** applies the previewed list. New files stay where they are; files that changed after the preview are skipped with a reason.
- Every file of a run has its own result, including the ones that were not moved.
- A move is made through a handle to the checked file, so a file or folder swapped at the last moment is not moved.
- After an interruption the journal, run status and returns are reconciled on the next start.

### History and review

- History is paged and searches the whole journal; all files of a run are available.
- Filters for cleanups, previews, returns and problems. Export without personal paths and a journal backup.
- Sending a file to the Recycle Bin asks for confirmation and says whether Kempt ever moved that file.

### Speed and background use

- Planning a large folder is many times faster and stops quickly when cancelled.
- PDF reading runs in a separate process with time and memory limits.
- Closing the window now quits Kempt after the current operation. The notification-area icon is an optional setting; while the window is hidden its page is unloaded. The daily schedule does not need the window.

### Privacy and safety

- Learned project profiles only suggest; they no longer move files on their own. They can be erased, and reading document contents can be switched off.
- The window loads only its own packaged files and has no clipboard access.
- `kempt harden` checks and blocks every Kempt executable.
- A new setup schedules a check only; automatic moving is a separate choice.

### Upgrading from 0.2.x

- The journal is upgraded on first use. A verified copy of the previous journal is kept in `data\backups`.
- 0.2.2 cannot open an upgraded journal. To go back, restore that copy over `journal.db` (remove `journal.db-wal` and `journal.db-shm`) before starting the old version.
- Files can be moved only on NTFS volumes.
