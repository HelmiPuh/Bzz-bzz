# Bzz bzz

Microphone noise suppression (RNNoise) with an input sensitivity threshold, microphone test and system tray mode. Windows 10/11.

Requires a virtual audio cable (e.g. VB-CABLE). The app's output is the cable's input; applications use the cable's output as the microphone.

(For now, the interface is only available in Russian)
## Run

```
python -m pip install -r requirements.txt
python bzz.py
```

## Build exe

`build.bat` → `dist\BzzBzz.exe`
