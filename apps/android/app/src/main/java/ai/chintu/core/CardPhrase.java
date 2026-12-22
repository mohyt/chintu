package ai.chintu.core;

import java.text.Normalizer;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Board phrases said to the phone: "add a card ...", "create a task ...", "remind me to ...". Each becomes one card
 * with the label task, read back before it is posted. "remind me to" is always the owner's own to-do (unticked); the
 * other two are ticked for an agent only when the words say agent. Anything else is not a card phrase (null), so it
 * stays a conversation.
 */
public final class CardPhrase {
    public enum Answer { YES, NO, OTHER }

    private static final Pattern PHRASE = Pattern.compile(
            "^(?:(?:hey |ok |okay )?chintu[\\s,.:;!-]*)?(?:please )?(add (?:a |an |one )?(?:new )?(?:agent )?card|create (?:a |an |one )?(?:new )?(?:agent )?task|remind me)\\b"
                    + "([\\s,.:;-]*)(.*)$", Pattern.CASE_INSENSITIVE);
    /** "for an agent", "assign it to the agent", "by an agent": ticks the card and is not part of the title. */
    private static final Pattern AGENT = Pattern.compile(
            "(?:^|[\\s,;]+)(?:and )?(?:for|by|assign(?:ed)?(?: it)? to|give it to|have) (?:an|the|a) agent\\b(?: to\\b)?[\\s,;:]*",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern LEAD = Pattern.compile("^(?:to|that|called|titled|named|saying|about|for me to|for me)\\b[\\s,:;]*",
            Pattern.CASE_INSENSITIVE);

    private static final List<String> YES = Arrays.asList("yes", "yeah", "yep", "yup", "sure", "ok", "okay", "yes please",
            "do it", "go ahead", "add it", "confirm", "confirmed", "approve", "approved", "correct", "right", "that s right",
            "thats right", "sounds good", "please do", "yes add it", "yes do it");
    private static final List<String> NO = Arrays.asList("no", "nope", "nah", "no thanks", "cancel", "don t", "dont",
            "do not", "deny", "denied", "never mind", "nevermind", "forget it", "stop", "not now", "don t add it", "no don t");

    private final String title;
    private final boolean assignToAgent;
    private final boolean reminder;

    private CardPhrase(String title, boolean assignToAgent, boolean reminder) {
        this.title = title;
        this.assignToAgent = assignToAgent;
        this.reminder = reminder;
    }

    public String title() { return title; }
    /** Always task in phase 1. */
    public String label() { return "task"; }
    public boolean assignToAgent() { return assignToAgent; }
    public boolean reminder() { return reminder; }

    /** What Chintu says before posting; the owner answers yes or no. */
    public String readBack() {
        return "Add a card: " + title + ", label task, " + (assignToAgent ? "for an agent" : "for you") + "?";
    }

    /** The card in an utterance, or null when it is not a board phrase or names nothing to do. */
    public static CardPhrase parse(String utterance) {
        if (utterance == null) return null;
        String text = Normalizer.normalize(utterance, Normalizer.Form.NFKC).replaceAll("[\\p{Z}\\s]+", " ").trim();
        Matcher m = PHRASE.matcher(text);
        if (!m.matches()) return null;
        boolean reminder = m.group(1).toLowerCase(Locale.ROOT).startsWith("remind");
        String rest = m.group(3).trim();
        if (reminder) {
            // "remind me to X", "remind me that X", "remind me about X"; "remind me" alone is not a card.
            Matcher lead = LEAD.matcher(rest);
            if (!lead.lookingAt()) return null;
            rest = rest.substring(lead.end());
            return make(rest, false, true);
        }
        boolean agent = m.group(1).toLowerCase(Locale.ROOT).contains("agent");
        // "create a task list for the sprint" asks for a task list, not a card: after "create a task" the words must
        // be set off ("create a task: …", "create a task to …", "create a task for an agent …"). Cards are Chintu's
        // own word, so "add a card …" needs nothing more.
        if (m.group(1).toLowerCase(Locale.ROOT).startsWith("create") && !m.group(2).matches(".*[,.:;-].*")
                && !LEAD.matcher(rest).lookingAt() && !AGENT.matcher(" " + rest).lookingAt()) return null;
        Matcher named = AGENT.matcher(rest);
        StringBuilder kept = new StringBuilder();
        int from = 0;
        while (named.find()) {
            agent = true;
            kept.append(rest, from, named.start()).append(' ');
            from = named.end();
        }
        kept.append(rest.substring(from));
        rest = kept.toString().trim();
        Matcher filler = LEAD.matcher(rest);
        if (filler.lookingAt()) rest = rest.substring(filler.end());
        return make(rest, agent, false);
    }

    private static CardPhrase make(String rest, boolean agent, boolean reminder) {
        String title = rest.replaceAll("\\s+", " ").replaceAll("^[\\s,.:;-]+|[\\s,.;:!?-]+$", "").trim();
        if (title.isEmpty()) return null;
        if (title.length() > 300) title = title.substring(0, 300).trim();
        title = title.substring(0, 1).toUpperCase(Locale.ROOT) + title.substring(1);
        return new CardPhrase(title, agent, reminder);
    }

    /** A whole short yes or no; anything longer is OTHER so a real instruction is never swallowed. */
    public static Answer answer(String text) {
        String said = VoiceCommand.normalize(text);
        if (said.startsWith("chintu ")) said = said.substring("chintu ".length());
        if (said.endsWith(" chintu")) said = said.substring(0, said.length() - " chintu".length());
        if (said.endsWith(" please") && !YES.contains(said)) said = said.substring(0, said.length() - " please".length());
        if (YES.contains(said)) return Answer.YES;
        if (NO.contains(said)) return Answer.NO;
        return Answer.OTHER;
    }
}
