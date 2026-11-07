import assert from "node:assert/strict";
import test from "node:test";
import { canManageTeam, inviteLink, readInviteToken } from "./src/lib/live/team.ts";

test("inviteLink builds an encoded link on the app origin", () => {
  assert.equal(inviteLink("https://app.example.com/", "a-b_c"), "https://app.example.com/invite?token=a-b_c");
  assert.equal(inviteLink("http://localhost:5173", "x+y/z"), "http://localhost:5173/invite?token=x%2By%2Fz");
});

test("readInviteToken round-trips and rejects blanks", () => {
  assert.equal(readInviteToken(new URL(inviteLink("http://h", "x+y/z")).search), "x+y/z");
  assert.equal(readInviteToken("?token=%20"), null);
  assert.equal(readInviteToken(""), null);
});

test("only admins manage the team", () => {
  assert.equal(canManageTeam("admin"), true);
  for (const role of ["partner", "manager", "preparer", "client", null]) assert.equal(canManageTeam(role), false);
});
