// What a CA does on the Tally machine to pair the connector; shown in Settings and on the import page.
export const setupSteps = [
  "On the PC where TallyPrime runs, click Download TallyConnector.exe and open it. If Windows shows \"Windows protected your PC\", click More info > Run anyway.",
  "In TallyPrime press F1 (Help) > Settings > Connectivity, set \"TallyPrime acts as\" to Server or Both, port 9000, restart Tally and open the company.",
  "Run TallyConnector.exe, paste the server URL and a connector token, click Pair.",
  "Pick the Tally company and the client it belongs to, choose the financial year, click Sync.",
];
