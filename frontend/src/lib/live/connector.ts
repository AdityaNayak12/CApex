// What a CA does on the Tally machine to pair the connector; shown in Settings and on the import page.
export const setupSteps = [
  "Download TallyConnector.exe from your administrator.",
  "In TallyPrime press F1 (Help) > Settings > Connectivity, set \"TallyPrime acts as\" to Server or Both, port 9000, restart Tally and open the company.",
  "Run TallyConnector.exe, paste the server URL and a connector token, click Pair.",
  "Pick the Tally company and the client it belongs to, choose the financial year, click Sync.",
];
