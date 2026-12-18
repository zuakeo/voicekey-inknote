' Launch the VoiceNotes floating ball together with its watchdog.
' Safe to double-click at any time: the single-instance mutex makes extra
' launches exit immediately, so this never creates duplicates.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = here
sh.Run """" & here & "\.venv312\Scripts\pythonw.exe"" """ & here & "\vk_watchdog.pyw""", 0, False
