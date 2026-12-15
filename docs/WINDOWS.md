# Native Windows W1 candidate

Target a native Windows 10 or 11 x64 host with a local fixed NTFS drive, Python 3.11+ x64 with the Python launcher, Git for Windows, PowerShell, and a native Codex executable. Use a developer-controlled checkout and local profile. Keep the Windows state separate from macOS state.

## Qualification

Place the reviewed candidate checkout on the Windows PC. Run these commands from its root in PowerShell.

```powershell
py -3 --version
git --version
codex.exe --version
powershell.exe -NoProfile -File .\qualify-windows.ps1
```

For Antigravity Desktop on Windows (no Codex or `agy` CLI required):

```powershell
py -3 -m aiauto doctor --runtime antigravity
powershell.exe -NoProfile -File .\qualify-windows.ps1 -Runtime antigravity
```

If Codex is installed outside PATH, set `AI_AUTO_CODEX_BIN` to the full path of its native `.exe` for the current PowerShell session. If the machine's script policy blocks the qualification script, use the machine's approved code-signing or script review procedure. The qualification does not change policy.

The script checks prerequisites, runs seven mandatory test groups on disposable fixtures, sends diagnostic details to stderr, emits a single JSON record to stdout, and exits nonzero for failure, skipped tests or an incomplete suite. No Codex task is launched. The checks cover guarded path traversal, case aliases, hard links and junctions, install and partial retry, no-clobber publication, cross-process locks, cross-store ownership and reconciliation, timeout and descendant cleanup, cancellation, PowerShell argv fidelity, complete bound verification logs, workspace invalidation, memory freshness, and the interactive acceptance workflow.

## Installation and daily use

After qualification, install from the AI-Auto checkout with the target project's explicit Git root.

```powershell
$Project = 'C:\path\to\project'
py -3 -m aiauto install-work --project $Project
py -3 -m aiauto task --project $Project upgrade --confirm-inventory
```

For Antigravity Desktop projects, pass `--runtime antigravity` to `install-work`:

```powershell
py -3 -m aiauto install-work --runtime antigravity --project $Project
```

Include each known custom task store with `--include-store` during checkout upgrade. Review a differing installation and obtain authorization before using `--replace`. Start a Codex conversation in the project and invoke `$aiauto-work`. Use the host verification command returned by `advance --register-check CHECK` verbatim in PowerShell, then resume the same approved task. The handoff uses PowerShell expressions to decode literal executable and bridge paths. The local bridge validates the encoded argument vector before reconstructing it and rechecking the approved contract and attempt. The payload is reversible and must be handled with the same care as the approved command. The collector retains full stdout and stderr and displays the captured output after the job stops.

## Boundary and limitations

- Windows directory handles keep each checked ancestor open without delete sharing and anchor subsequent child operations. The backend rejects reparse points, unsupported views of the drive, Windows device names, alternate data streams, and hard-linked artifacts. The installer uses a same-directory, no-clobber rename on NTFS for new files. Existing POSIX publication paths and installed skill bytes are preserved.
- Stores use exclusive byte-range locks and the existing lock order and checkout owner records. Coordination uses the profile resolved from the process account token, independently of environment variables. A profile lookup failure blocks coordination. If a privately exercised prerelease used an alternate coordination directory, reconcile its outstanding attempts with that original version and environment before adopting this candidate. No alternate root is imported or used as a fallback. Windows namespaces require a developer-owned private DACL. The account, SYSTEM and local Administrators are trusted. New artifacts get a protected DACL. Keep store parents and managed checkout paths under operator control. Publication assumes the authorized operator controls writers to the managed directory.
- Jobs are assigned at process creation and have kill-on-close enabled, without breakaway flags. Failure to attach or confirm cleanup fails closed. Processes launched indirectly through external services, schedulers or out-of-job brokers are outside the job boundary. A forcibly terminated controller can leave incomplete logs or a task reservation, which requires the existing reconciliation workflow. Jobs already imposed by hosting software may prevent nested job creation.
- Approved Windows verification commands must name native executables. Use an explicit interpreter executable and script arguments for scripts. Batch files and shell association are outside scope. Child executables must interpret the standard Windows command-line quoting convention for exact argv behavior. Windows command-line and filesystem path length limits apply.
- Git uses canonical checkout path and NTFS volume and file identity. Workspaces with case-aliased Git paths or unsupported index entries fail closed. Store and receipt bindings are local to the checkout. Do not copy macOS stores, receipts, or approvals into Windows state.
- UNC paths, mapped shares, substituted drives, junction-backed paths, non-NTFS filesystems, and unsupported reparse-based executables are outside W1. Case-sensitive directories and hosts without case-sensitivity queries or creation-time job assignment are unsupported. The auxiliary agent bundle is unavailable on native Windows.
- Runtime discovery and deterministic checks do not qualify an actual Codex inference session. An authorized native Codex run would require separate evidence and authorization. WSL is outside W1.

Native interfaces: [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew), [NtCreateFile](https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile), [LockFileEx](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfileex), [GetUserProfileDirectoryW](https://learn.microsoft.com/en-us/windows/win32/api/userenv/nf-userenv-getuserprofiledirectoryw), [rename buffer](https://learn.microsoft.com/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information), [process thread attributes](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute), [job objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).
