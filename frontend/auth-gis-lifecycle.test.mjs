import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const appSource = readFileSync(new URL("./src/App.tsx", import.meta.url), "utf8");
const viteSource = readFileSync(new URL("./vite.config.ts", import.meta.url), "utf8");

const authScreenStart = appSource.indexOf("function AuthScreen(");
const pageGuardStart = appSource.indexOf("let googleGisInitialized = false;");
assert.ok(pageGuardStart >= 0 && pageGuardStart < authScreenStart);
assert.doesNotMatch(appSource.slice(authScreenStart), /googleInitializedRef/);
assert.match(appSource, /let googleCredentialResponse: \(\(response: any\) => void\) \| null = null;/);
assert.equal((appSource.match(/window\.google\.accounts\.id\.initialize\(/g) || []).length, 1);
assert.equal((appSource.match(/window\.google\.accounts\.id\.renderButton\(/g) || []).length, 1);

const initializeStart = appSource.indexOf("const initializeGoogle = () =>");
const initializeEffectStart = appSource.lastIndexOf("useEffect(", initializeStart);
const initializeEffectEnd = appSource.indexOf("  }, [googleClientId]);", initializeStart);
assert.ok(initializeStart > initializeEffectStart);
assert.ok(initializeEffectEnd > initializeStart);
const initializeEffect = appSource.slice(initializeEffectStart, initializeEffectEnd);
assert.match(initializeEffect, /googleGisInitialized/);
assert.match(initializeEffect, /callback: \(response: any\) => googleCredentialResponse\?\.\(response\)/);
assert.match(initializeEffect, /window\.addEventListener\("load", initializeGoogle\)/);
assert.match(initializeEffect, /window\.removeEventListener\("load", initializeGoogle\)/);
assert.match(appSource, /googleCredentialResponse = handleGoogleCredentialResponse;/);
assert.match(appSource, /if \(googleCredentialResponse === handleGoogleCredentialResponse\) \{\s*googleCredentialResponse = null;\s*\}/);

const renderStart = appSource.indexOf("const renderGoogleButton = () =>");
const renderEffectStart = appSource.lastIndexOf("useEffect(", renderStart);
const renderEffectEnd = appSource.indexOf("  }, [googleClientId, mode, pendingGoogleToken]);", renderStart);
assert.ok(renderStart > renderEffectStart);
assert.ok(renderEffectEnd > renderStart);
assert.match(appSource.slice(renderEffectStart, renderEffectEnd), /window\.google\.accounts\.id\.renderButton/);

assert.match(viteSource, /server:\s*\{[\s\S]*headers:\s*browserHeaders/);
assert.match(viteSource, /preview:\s*\{[\s\S]*headers:\s*browserHeaders/);
assert.match(viteSource, /"Cross-Origin-Opener-Policy":\s*"same-origin-allow-popups"/);

console.log("GIS lifecycle regression check passed");
