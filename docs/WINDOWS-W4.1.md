# W4.1 native Windows remediation

Native Windows validation on 2026-12-03 (Europe/Moscow), baseline ccdff82ebb9adb12b2cc2cbf797a4a1e56c84139, branch feature/windows-native. No inference, dependencies, global configuration changes, commit or push.

## Confirmed publication cause

The checked directory chain retained handles with FILE_SHARE_READ only (1). NtSetInformationFile class 10 uses FILE_RENAME_INFORMATION.RootDirectory and internally opens the target directory for FILE_WRITE_DATA | SYNCHRONIZE. The retained target-directory guard denied that write open. A disposable local NTFS fixture reproduced WinError 32 with the source stream closed and no destination file. Changing only directory sharing to READ | WRITE (3) made the identical operation succeed. The new regression injects the original guard behavior and requires WinError 32 before testing successful publication.

Installer inspection confirmed its temporary writer and destination verification reader close before publish_new/replace_file. Record-store save_record likewise closes and fsyncs its temporary stream before replace_file; its retained lock belongs to .lock, not the renamed source or destination. Both publication paths therefore hit the confirmed directory sharing conflict. Native record creation and replacement pass. Source handles without delete sharing still cause WinError 32; an open replacement target causes WinError 5 on this NTFS host. These are distinct from the directory conflict.

Directory guards now share reads and writes while continuing to deny delete sharing at every ancestor. Desired access, checked traversal and lifetime remain intact. No rename-buffer layout or replace/no-clobber flags changed. Source DELETE access remains required. No retries, sleeps, path-based publication or check-then-rename were added. Existing file sharing, link/reparse rejection, containment, authorized replacement, lock ownership and checkout coordination remain intact. macOS code is unchanged.

## Additional qualification blockers resolved

After publication worked, full qualification exposed three further native issues. Newly created directories inherited an ACL containing CodexSandboxUsers, which private-store validation correctly rejected. Creation now uses the same protected account/SYSTEM/Administrators DACL as artifact files; existing directory ACLs are not changed and validation is retained.

ReOpenFile on an NtCreateFile directory guard returned WinError 5 for enumeration. An empty-name relative NtCreateFile now reopens the same guarded directory with an independent scan cursor. This preserves handle anchoring and avoids a path lookup. Repeated enumeration is covered.

A short successful Python process left a live conhost.exe in the job, so verification correctly reported INCOMPLETE. Disposable instrumentation identified that process by PID and executable image. DETACHED_PROCESS replaces CREATE_NO_WINDOW to prevent console-host creation. Job assignment at creation, descendant rejection, timeout/cancellation and kill-on-close checks remain intact. No descendant is ignored, and no retry was added. A short native command regression and the mandatory process-tree group pass.

## Native results

Command: powershell.exe -NoProfile -File .\qualify-windows.ps1

All seven groups passed: test_artifact_paths, test_cancellation, test_installation, test_interactive_acceptance, test_legacy_bound_receipts, test_locking, test_process_tree. Ran 7 tests in 42.851 seconds; errors 0, failures 0, skipped 0; exit 0. Complete emitted JSON is in windows-w4.1-qualification.json. Qualification code and assertions are unchanged.

Focused command: py -3 -X utf8 -B -m unittest -v tests.test_windows_publication tests.test_w2 tests.test_platform tests.test_deployment.WorkSkillInstallationTests.test_fresh_install_and_identical_update tests.test_deployment.WorkSkillInstallationTests.test_customized_install_requires_explicit_replacement tests.test_deployment.WorkSkillInstallationTests.test_interruption_after_publication_leaves_recoverable_partial_install tests.test_deployment.WorkSkillInstallationTests.test_unrelated_hard_link_is_rejected_even_with_replace tests.test_deployment.WorkSkillInstallationTests.test_exclusive_publication_preserves_a_racing_destination tests.test_deployment.WorkSkillInstallationTests.test_requires_explicit_git_root

All 20 tests passed on Windows in 1.669 seconds; no skips, errors or failures. This includes eight new native regressions, four W2 checks, two platform handoff checks and six installer regressions. Unsafe junction rejection additionally ran in mandatory artifact_paths. No full portable test-suite claim is made.

An initial qualification attempt exposed inherited GIT_CONFIG_COUNT entries whose empty values were lost in Windows PowerShell 5.1. Subsequent runs removed GIT_CONFIG_COUNT only from the launching tool process environment. No Git global configuration or qualification checks were changed. Earlier diagnostic runs failed before the fixes; the recorded JSON is the final successful run.

## Limits

Codex 0.154.0 remains UNVERIFIED_VERSION against historical 0.171.0-alpha.13.2. Native model execution remains a separate qualification step. Existing local NTFS, private-store, trusted-operator, native executable, path and job containment limitations in WINDOWS.md still apply. No application project was modified; installation/lifecycle tests use disposable projects.

## Microsoft references

- [FILE_RENAME_INFORMATION](https://learn.microsoft.com/en-us/windows-hardware/drivers/ddi/ntifs/ns-ntifs-_file_rename_information): RootDirectory target open and FILE_WRITE_DATA compatibility, source DELETE requirements and replacement restrictions.
- [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew): write/delete sharing and ERROR_SHARING_VIOLATION.
- [MS-FSA product behavior appendix](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fsa/4e3695bd-7574-4f24-a223-b4679c065b63): inspected as requested; the retrieved appendix did not supply the specific directory-sharing explanation. That explanation is in FILE_RENAME_INFORMATION.
- [ReOpenFile](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-reopenfile): directory flags; failure on the native guards was established experimentally.
