' VoiceKey receiver: start supervisor silently (no window)
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = here
sh.Run """" & here & "\.venv312\Scripts\pythonw.exe"" """ & here & "\_supervisor.py""", 0, False
