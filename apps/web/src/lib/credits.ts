/** A registered account's credits come back at the start of each UTC day. */
export function nextCreditRefill(now: Date = new Date()): Date {
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1));
}

/** What to tell someone who has no credits left. A demo account is never refilled.
 *  The app calls a credit a message, since each message sent uses one. */
export function outOfCreditsMessage(isDemo: boolean, now: Date = new Date()): string {
  if (isDemo) return "You've used all the messages in this demo. Create an account to keep going, or try another demo later.";
  const time = nextCreditRefill(now).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return `You've used all of today's messages. They refill at ${time}.`;
}
