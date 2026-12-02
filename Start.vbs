' Launches Wildlife AI Editor without showing a console window.
' Output (including any startup error) is written to start.log in this folder.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)
sh.Run "cmd /c npm.cmd start > start.log 2>&1", 0, False
