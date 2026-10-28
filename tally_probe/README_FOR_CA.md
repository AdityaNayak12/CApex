# Tally Probe: instructions

Tally Probe copies data **out of** Tally into a zip file. It only reads. It never
changes anything in Tally and never uploads anything; you send the zip back yourself.

It takes 2 to 15 minutes depending on the size of the company.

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
in Command Prompt, in the folder holding the file, run:

    python tally_probe.py

Answer the questions:

- **Company number**: pick the company from the list (or type its exact name).
- **From / To date**: press Enter for the last financial year, or type dates like `20250401`.
- **Tally edition and version**: shown at the top of the Tally window (e.g. "TallyPrime 4.1 Silver"). Optional.

Leave it running until it prints **"Send this file back"**.

## 3. Send the zip back

A file named like `tally_probe_<Company>_<date>.zip` appears next to the program.
Send that file. It contains the company's accounting data, so share it privately
(Google Drive with restricted access, not a public link).

If anything says FAILED, still send the zip. The failures are useful too.

## Problems

| Message | Fix |
|---|---|
| `Cannot reach Tally at localhost:9000` | Step 1 not done, Tally closed, or a different port number is set. |
| `not in Tally's company list` | Open the right company in Tally, then run again. |
| Windows Firewall pop-up | Not expected (the probe only talks to Tally on this computer). Click Cancel. |
