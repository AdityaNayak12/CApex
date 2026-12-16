# Tally Probe: instructions

Tally Probe checks how your Tally answers our Tally Connector and saves the results in a
zip file. It only reads. It never changes anything in Tally and never uploads anything;
you send the zip back yourself.

It takes about 10 minutes, and never more than 20, however large the company is. If Tally
stops answering, it stops within a minute and tells you what to look at.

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
2. **Company**: check the company. Pick the one that holds the most years of data.
   The probe chooses the dates itself from the company's books.
3. **Tally edition and version**: shown at the top of the Tally window (e.g. "TallyPrime 4.1 Silver").
4. **Include Tally's replies in the zip**: leave it ticked if you can share accounting data
   with us; it lets us check the results ourselves. Untick it to send only the results.
5. Press **Start**. Don't use Tally while it runs. Leave the window open until it says
   **"Finished. Send this file back"**. **Open folder** shows the zip.

**Stop** ends the run after the current request and still writes the zip.
`RESULTS.txt` inside the zip lists each check with PASS or FAIL.

(To answer the same questions in Command Prompt instead, run `python tally_probe.py --console`.)

## 3. Send the zip back

A file named like `tally_probe_<Company>_<date>.zip` appears next to the program.
The window shows its full path.
Send that file. With "Include Tally's replies" ticked it contains some of the company's accounting data,
so share it privately (Google Drive with restricted access, not a public link).

If anything says FAILED, still send the zip. The failures are useful too.

## Problems

| Message | Fix |
|---|---|
| `Cannot reach Tally at localhost:9000` | Step 1 not done, Tally closed, or a different port number is set. |
| `not in Tally's company list` | Open the right company in Tally, then run again. |
| `Tally did not answer a tiny request` | A message, prompt or "please wait" is open in Tally. Close it, make sure the company is open, then press Start again. Restart Tally if nothing is shown. |
| Windows Firewall pop-up | Not expected (the probe only talks to Tally on this computer). Click Cancel. |
