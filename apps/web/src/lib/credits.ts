/** A registered account's credits come back at the start of each UTC day. */
export function nextCreditRefill(now: Date = new Date()): Date {
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1));
}

/** Whether a message is the press of Approve or Reject on a card ("approve 1a2b3c4d"). The server
 *  charges nothing for one, so it can be sent with no messages left. */
export function isApprovalCommand(text: string): boolean {
  return /^(approve|reject)(\s+[0-9a-f]{8})?$/i.test(text.trim());
}

/** What to tell someone who has no credits left. A demo account is never refilled.
 *  The app calls a credit a message, since each message sent uses one. */
export function outOfCreditsMessage(isDemo: boolean, now: Date = new Date()): string {
  if (isDemo) return "You've used all the messages in this demo. Create an account to keep going, or try another demo later.";
  const time = nextCreditRefill(now).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `You've used all of today's messages. They refill at ${time}.`;
}
