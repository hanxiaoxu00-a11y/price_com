Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
shell.CurrentDirectory = fs.GetParentFolderName(WScript.ScriptFullName)
If Not fs.FolderExists("data") Then fs.CreateFolder("data")
shell.Run "cmd /c python -X utf8 -u -m pricecom listen >> data\listener.log 2>&1", 0, False
