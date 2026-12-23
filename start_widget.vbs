Set objShell = CreateObject("WScript.Shell")
Set objFSO = CreateObject("Scripting.FileSystemObject")
strDir = objFSO.GetParentFolderName(WScript.ScriptFullName)
objShell.CurrentDirectory = strDir

strCondaPy = objShell.ExpandEnvironmentStrings("%USERPROFILE%\miniconda3\pythonw.exe")
If objFSO.FileExists(strCondaPy) Then
    strPython = """" & strCondaPy & """"
Else
    strPython = "pythonw.exe"
End If

objShell.Run strPython & " """ & strDir & "\main.py""", 0, False
