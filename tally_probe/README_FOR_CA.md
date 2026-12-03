# Tally Probe: instructions

Tally Probe copies data **out of** Tally into a zip file. It only reads. It never
changes anything in Tally and never uploads anything; you send the zip back yourself.

It takes 5 minutes for a small company and up to an hour for a large one.

## 1. Turn on Tally's data port (one time)

1. Open TallyPrime.
2. Press **F1 (Help) > Settings > Connectivity** (in Tally.ERP 9: **F12 > Advanced Configuration**).
3. Set **TallyPrime acts as** to **Server** (or **Both**).
4. Set **Port** to **9000**.
5. Save, then close and reopen Tally.
6. **Open the company** you want to export. Keep Tally open while the probe runs.

## 2. Run the probe

**If you got `TallyProbe.exe`:** double-click it. Windows may show a blue
"Windows protected your PC" box. Click **More info > Run anyway**. (The app is not
code-signed yet. That is the only reason for the warning.)

**If you got `tally_probe.py`:** install Python from python.org (tick "Add to PATH"), then
double-click the file, or in Command Prompt, in the folder holding the file, run:

    python tally_probe.py

The Tally Probe window opens:

1. Press **Connect**. The company list fills in from Tally.
2. **Company**: check the company. You can pick another from the list.
3. **From / To**: the last financial year is filled in. Change it if asked, as dates like `20250401`.
4. **Tally edition and version**: shown at the top of the Tally window (e.g. "TallyPrime 4.1 Silver").
5. Press **Start export**. Leave Tally and the window open until it says **"Finished. Send this file back"**.
   **Open folder** shows the zip.

(To answer the same questions in Command Prompt instead, run `python tally_probe.py --console`.)

## 3. Send the zip back

A file named like `tally_probe_<Company>_<date>.zip` appears next to the program.
The window shows its full path.
Send that file. It contains the company's accounting data, so share it privately
(Google Drive with restricted access, not a public link).

If anything says FAILED, still send the zip. The failures are useful too.

## Problems

| Message | Fix |
|---|---|
| `Cannot reach Tally at localhost:9000` | Step 1 not done, Tally closed, or a different port number is set. |
| `not in Tally's company list` | Open the right company in Tally, then run again. |
| Windows Firewall pop-up | Not expected (the probe only talks to Tally on this computer). Click Cancel. |
