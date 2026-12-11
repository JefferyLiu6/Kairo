import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { EntryBrand } from "./EntryBrand";
import { CONTACT_EMAIL, POLICIES_UPDATED } from "../lib/site";

function LegalPage({ title, children }: { title: string; children: ReactNode }) {
  return <div className="entry-home">
    <header className="entry-nav"><EntryBrand /><nav aria-label="Account">
      <Link to="/login">Sign in</Link><Link to="/signup">Create account</Link>
    </nav></header>
    <main className="entry-content entry-legal">
      <h1>{title}</h1>
      <p className="entry-legal-date">Last updated {POLICIES_UPDATED}</p>
      {children}
    </main>
    <LegalFooter />
  </div>;
}

/** The footer of the public pages. `children` are links shown before the policy links. */
export function LegalFooter({ children }: { children?: ReactNode }) {
  return <footer className="entry-foot"><span>© {new Date().getFullYear()} Kairo</span>
    <nav aria-label="Footer">{children}<Link to="/privacy">Privacy</Link><Link to="/terms">Terms</Link></nav>
  </footer>;
}

const contact = <a href={`mailto:${CONTACT_EMAIL}`}>{CONTACT_EMAIL}</a>;

export function PrivacyPage() {
  return <LegalPage title="Privacy policy">
    <p>Kairo is a planning assistant run as an independent project, and it is in beta. This page says
      what it stores about you, who else receives it, who can read it, and how to take it with you or
      delete it.</p>

    <section className="entry-legal-notice" aria-labelledby="beta">
      <h2 id="beta">Kairo is in beta: your conversations are recorded and can be read</h2>
      <p>While Kairo is in beta, every conversation is recorded in full so that its faults can be found
        and fixed. Read this part before you use it.</p>
      <ul>
        <li><strong>What is recorded.</strong> Every message you send to Kairo and every reply, word for
          word, including anything you write to Kairo for your journal. With each one, whatever Kairo
          showed the AI model in order to answer: the parts of your schedule, tasks, habits and notes
          that it used, and the facts it remembers about you.</li>
        <li><strong>Sensitive things are recorded too.</strong> If you tell Kairo something private,
          such as a health, money or relationship matter, the message you wrote is recorded like any
          other. Nothing is taken out of a message before it is recorded.</li>
        <li><strong>Where the record is kept.</strong> At LangSmith, a service run by LangChain, Inc.,
          which is separate from the server that holds your account. A record is not labelled with your
          name or email address, but it is not anonymous: anything you wrote in a message, and
          anything Kairo remembers about you that it used, is in it as written.</li>
        <li><strong>Who can read it.</strong> The person who runs Kairo, to work out why the assistant
          got something wrong. Kairo does not sell these records, give anyone else access to them, or
          use them to train AI models.</li>
        <li><strong>Demo sessions are recorded in the same way.</strong></li>
        <li><strong>How long a record is kept.</strong> For no longer than one year from the
          conversation, and then it is removed.</li>
        <li><strong>Deleting your account does not delete these records.</strong> They stay at LangSmith
          until that year is up. To have yours removed sooner, write to {contact}.</li>
      </ul>
      <p><strong>What this means for you:</strong> do not put anything into Kairo that you would not want
        the person running it to read. If that does not suit you, please do not use the beta.</p>
      <p>When the beta ends, or this recording changes, this page and the date at the top will say so.</p>
    </section>

    <h2>What Kairo stores</h2>
    <ul>
      <li><strong>Your account.</strong> Your email address, display name and a hash of your password,
        never the password itself. If you turn on an authenticator, its secret is stored encrypted.
        The time zone your browser last reported is kept too, so that a time you give, such as 4 PM,
        is your 4 PM when you are not online.</li>
      <li><strong>What you put in.</strong> Your schedule, tasks, habits, journal entries and notes, and
        the messages you exchange with Kairo.</li>
      <li><strong>What Kairo keeps to do its job.</strong> Facts and preferences it remembers about you,
        the changes it proposed and whether you approved them, and a record of what it did.</li>
      <li><strong>A connected calendar.</strong> If you connect Google Calendar, Kairo stores encrypted
        access tokens and a copy of your events.</li>
      <li><strong>Reminder emails, if you turn them on.</strong> They are off until you turn them on in
        Account security. While they are on, Kairo emails you when a task with a due time comes due.
        It stores that they are on and since when, and for each reminder the task’s internal
        identifier, when it was due and whether the email was sent. That record does not hold the
        task’s title. For the link in each email that turns reminders off, Kairo keeps a scrambled
        form of the link, not the link itself.</li>
      <li><strong>Sign-in and abuse limits.</strong> Your sign-in sessions, and counters that limit
        how often an account or network address can make requests. The counters hold a hash of the
        address, not the address.</li>
      <li><strong>How many web searches you ran today.</strong> Kairo looks things up on the web for
        an account a few times a day. To count them it keeps one number with the day’s date. It does
        not keep what was searched for.</li>
      <li><strong>Figures about the service.</strong> For each request: the time, which part of Kairo
        was asked, whether it worked and how long it took. These hold no account, no address and no
        text, and are deleted after 30 days.</li>
      <li><strong>Replies you report.</strong> Under each of Kairo’s replies is “Report this reply”.
        If you use it, Kairo stores the message you sent, that reply and any note you add, with the
        internal identifier of your account, so the person who runs Kairo can see what went wrong.
        Nothing is sent unless you press Send, and nothing else from your account goes with it.
        Feedback you write in the guide is kept the same way: what you wrote, with that
        identifier.</li>
      <li><strong>A record of what the person who runs Kairo does.</strong> Each time they look up,
        disable, enable or delete an account, the time and the account’s internal identifier are
        written down. The record does not hold your email address.</li>
    </ul>
    <p>Kairo sets one cookie, which keeps you signed in. It has no advertising and no analytics tracking.</p>

    <h2>Who else receives your data</h2>
    <p>Kairo sends your data to other services to do what you ask of it and, during the beta, to find
      and fix its faults.</p>
    <ul>
      <li><strong>An AI model provider (OpenAI or Anthropic).</strong> Your message, and the parts of
        your schedule, tasks and notes needed to answer it, are sent to produce a reply.</li>
      <li><strong>LangSmith,</strong> which keeps the record of your conversations described at the top
        of this page.</li>
      <li><strong>Sentry,</strong> which records errors: what went wrong and where in the program. It is
        not sent your messages, your email address or what you have stored. An error report can name
        the internal identifier of the account it happened to.</li>
      <li><strong>Google,</strong> if you connect Google Calendar: events are read from your calendar,
        and changes you make or approve are written to it.</li>
      <li><strong>A web search provider,</strong> when answering needs a search: the search words are
        sent. Kairo asks you first when a search looks like it contains private details.</li>
      <li><strong>Brevo,</strong> which delivers Kairo’s email: your address and the message, such as a
        verification link or a security notice. If you turn on reminder emails, each reminder goes
        through Brevo as well: your address, the task’s title, which is also the subject line, and
        when it is due. Brevo keeps its own record of the email it delivers, which can include the
        subject line and the text, and the person who runs Kairo can see that record.</li>
      <li><strong>Vercel and Oracle Cloud,</strong> which host the web app and the server.</li>
      <li><strong>Your browser’s speech service,</strong> if you use voice input. Your browser, not
        Kairo, turns speech into text and may send the audio to its maker.</li>
    </ul>
    <p>Your data is not sold, and Kairo does not use it to train models.</p>

    <h2>Who can read it</h2>
    <p>The person who runs Kairo has access to the server, so they are able to read what is stored on
      it, and during the beta they can read the recorded conversations at LangSmith. They look at them
      to find and fix faults, and for no other purpose. Kairo gives no one else access.</p>
    <p>Kairo also has a page for the person who runs it. To open it they must sign in with a second
      factor, and everything they do there is recorded. On it they can:</p>
    <ul>
      <li><strong>Look up an account by its exact email address</strong> and see its name, when it was
        created and last used, whether its email is verified, whether two-step sign-in is on, how many
        messages it has left today and how many chat threads it has. The page does not show your
        schedule, tasks, notes or messages.</li>
      <li><strong>Read the replies you reported,</strong> as described above.</li>
      <li><strong>Disable an account</strong> that breaks the terms, which signs it out and stops it
        signing in but deletes nothing, or <strong>delete an account</strong> when its owner asks.
        You are sent an email whenever either happens to your account.</li>
      <li><strong>Pause sign-ups, the demo, chat or reminder emails</strong> for everyone, for example
        during a fault.</li>
      <li><strong>Invite someone by email address</strong> to try Kairo, and mark an account as a beta
        tester, which gives it more messages a day. If you were invited, Kairo kept your email
        address with the invitation until you accepted it, or for 7 days if you did not, and your
        account records that it is a beta tester.</li>
    </ul>

    <h2>How it is protected</h2>
    <p>Your data is kept on one server. Passwords are hashed, sign-in sessions are stored as hashes,
      and authenticator secrets and calendar tokens are encrypted. Your other records are stored on
      the server’s disk without separate encryption. Connections to Kairo use HTTPS.</p>

    <h2>How long it is kept</h2>
    <ul>
      <li><strong>On Kairo’s server:</strong> until you delete it or your account. A temporary demo
        account expires after 24 hours and is deleted afterwards.</li>
      <li><strong>In a backup:</strong> a backup of the server made before a deletion can still hold a
        copy for a limited time. Backups are used only to recover from a failure.</li>
      <li><strong>Recorded conversations at LangSmith:</strong> for no longer than one year from the
        conversation. Deleting your account, or a demo account expiring, does not remove them
        sooner.</li>
      <li><strong>Error reports at Sentry:</strong> until Sentry’s retention period ends.</li>
      <li><strong>Replies you reported:</strong> for 90 days, or until you delete your account if that
        is sooner.</li>
      <li><strong>The record of reminder emails:</strong> each entry for 30 days, and the scrambled
        form of an email’s turn-off link for 90 days, or until you delete your account if that is
        sooner. A reminder that was sent stays in your own mailbox, and in Brevo’s record for as
        long as Brevo keeps it.</li>
      <li><strong>The record of what the person who runs Kairo did:</strong> for one year. It names an
        account only by its internal identifier, so after an account is deleted it no longer points
        to anyone.</li>
    </ul>

    <h2>Your choices</h2>
    <ul>
      <li><strong>Take a copy.</strong> In the app, open Account security and choose Download my data.
        The copy holds what is on Kairo’s server, the replies you reported included; it does not
        include the records at LangSmith.</li>
      <li><strong>Delete everything on Kairo’s server.</strong> In Account security, choose Delete my
        account. Your account and everything Kairo stores in it are deleted, the replies you reported
        included, and Kairo’s access to a connected calendar is ended. If you cannot sign in, write
        to {contact} from the email address of your account and it will be deleted for you.</li>
      <li><strong>Have your recorded conversations removed.</strong> Write to {contact} from the email
        address of your account.</li>
      <li><strong>Turn reminder emails on or off</strong> in Account security. They are off unless
        you turned them on. Every reminder email also has a link that turns them off without
        signing in.</li>
      <li><strong>Disconnect your calendar</strong> at any time from the schedule panel. Kairo asks
        Google to end its access and deletes its copy of your events.</li>
      <li><strong>Ask.</strong> For anything else about your data, write to {contact}.</li>
    </ul>

    <h2>Children</h2>
    <p>Kairo is not meant for children under 13, and does not knowingly keep their data.</p>

    <h2>Changes to this page</h2>
    <p>This page is updated when Kairo changes how it handles your data, and the date at the top
      changes with it.</p>
  </LegalPage>;
}

export function TermsPage() {
  return <LegalPage title="Terms of use">
    <p>These are the terms for using Kairo. By creating an account or starting a demo, you agree to them.</p>

    <h2>What Kairo is</h2>
    <p>Kairo is a planning assistant run as an independent project, and it is in beta. It is offered
      as it is, may change, and may be unavailable or discontinued.</p>

    <h2>Your account</h2>
    <p>You need to be at least 13 to use Kairo. Give an email address you can read, keep your password
      to yourself, and use an account only for yourself. You are responsible for what is done from
      your account.</p>

    <h2>Your content</h2>
    <p>What you put into Kairo stays yours. You let Kairo store and process it to provide the
      service to you and, during the beta, to find and fix its faults. That includes sending it to the
      services named in the <Link to="/privacy">privacy policy</Link>, and it includes your
      conversations being recorded in full and read by the person who runs Kairo, as that policy
      describes.</p>

    <h2>Fair use</h2>
    <p>Do not use Kairo to break the law, to try to get at other people’s data, or to overload or
      disrupt the service. Accounts have a daily limit on messages.</p>

    <h2>The assistant can be wrong</h2>
    <p>Kairo uses AI models. It can misread a request, leave part of one out, or get a date or a
      detail wrong. Read what it proposes before you approve it, and check what it tells you. Do not
      rely on it for medical, legal or financial decisions, or as your only record of something
      that must not be missed. A reminder email can arrive late, be filed as spam or not arrive.</p>

    <h2>No guarantee</h2>
    <p>Kairo comes without warranties of any kind. It may lose data or be unavailable. Download a
      copy of anything you cannot afford to lose. As far as the law allows, the operator of Kairo is
      not liable for losses that come from using it or from being unable to use it.</p>

    <h2>Ending</h2>
    <p>You can delete your account at any time from Account security. An account that breaks these
      terms may be suspended or deleted.</p>

    <h2>Changes and contact</h2>
    <p>When these terms change, this page and the date at the top change with them. Questions go
      to {contact}.</p>
  </LegalPage>;
}
