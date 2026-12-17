import ai.chintu.core.DestinationMatcher;
import ai.chintu.core.VoiceCommand;
import java.util.Arrays;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

public final class VoiceCommandTest {
    private static int assertions;

    private static void check(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }

    private static void command(String text, VoiceCommand.Kind kind, String target) {
        VoiceCommand parsed = VoiceCommand.parse(text);
        check(parsed.kind() == kind, "Wrong command kind: " + text);
        check(target == null ? parsed.destinationName() == null : target.equals(parsed.destinationName()), "Wrong target: " + text);
        check(text.equals(parsed.utterance()), "Preserve original instruction: " + text);
    }

    private static void fresh(String text, String folder) {
        VoiceCommand parsed = VoiceCommand.parse(text);
        check(parsed.kind() == VoiceCommand.Kind.NEW_CONVERSATION, "Expected a new conversation: " + text);
        check(folder == null ? parsed.folderName() == null : folder.equals(parsed.folderName()), "Wrong folder: " + text);
        check(parsed.destinationName() == null, "A new conversation names no computer: " + text);
    }

    private static void match(String name, List<DestinationMatcher.Destination> saved,
                              DestinationMatcher.Status status, String id) {
        DestinationMatcher.Match result = DestinationMatcher.match(name, saved);
        check(result.status() == status, "Wrong match status: " + name);
        check(id == null ? result.destination() == null : id.equals(result.destination().id()), "Wrong destination: " + name);
    }

    public static void main(String[] args) {
        command("Chintu, connect me cobra ubuntu", VoiceCommand.Kind.SWITCH_DESTINATION, "cobra ubuntu");
        command("Chintu connect me to Cobra Ubuntu", VoiceCommand.Kind.SWITCH_DESTINATION, "cobra ubuntu");
        command("Chintu switch to my mac", VoiceCommand.Kind.SWITCH_DESTINATION, "my mac");
        command("  CHINTU: connect me to COBRA-UBUNTU!  ", VoiceCommand.Kind.SWITCH_DESTINATION, "cobra ubuntu");
        command("Chintu\u00a0switch\tto\nMy Mac.", VoiceCommand.Kind.SWITCH_DESTINATION, "my mac");
        command("ＣＨＩＮＴＵ， connect me to Cobra Ubuntu", VoiceCommand.Kind.SWITCH_DESTINATION, "cobra ubuntu");
        for (String text : Arrays.asList("Chintu", "Chintu!", "Chintu connect me", "Chintu connect me to",
                "Chintu switch to", "Chintu run the tests", "Chintu please connect me to mac", "Chintu stop listening")) {
            command(text, VoiceCommand.Kind.UNKNOWN_COMMAND, null);
        }
        // A new conversation, optionally in a named folder; nothing else in the sentence becomes a task.
        fresh("Chintu, new chat", null);
        fresh("Chintu new conversation.", null);
        fresh("CHINTU: start a new session", null);
        fresh("Chintu start new chat", null);
        fresh("Chintu, start over", null);
        fresh("Chintu, new chat in Downloads", "downloads");
        fresh("Chintu new conversation in the docs folder", "docs");
        fresh("Chintu, start a new chat inside my Chintu-Notes directory", "chintu notes");
        fresh("Chintu new session for Project Alpha", "project alpha");
        for (String text : Arrays.asList("Chintu new chat in", "Chintu new chat in the folder", "Chintu new chats",
                "Chintu a new chat", "Chintu new chat please")) {
            command(text, VoiceCommand.Kind.UNKNOWN_COMMAND, null);
        }
        command("Start a new chat in Downloads", VoiceCommand.Kind.TASK, null);
        DestinationMatcher.Destination notes = new DestinationMatcher.Destination("Documents/Chintu Notes", "Chintu Notes", "");
        DestinationMatcher.Destination docs = new DestinationMatcher.Destination("work/docs", "docs", "");
        match("chintu notes", Arrays.asList(notes, docs), DestinationMatcher.Status.MATCHED, "Documents/Chintu Notes");
        match(VoiceCommand.parse("Chintu new chat in my docs folder").folderName(), Arrays.asList(notes, docs),
                DestinationMatcher.Status.MATCHED, "work/docs");
        // Keyword inside ordinary speech and homonyms do not trigger routing.
        for (String text : Arrays.asList("Explain Chintu's architecture.", "Connect me to cobra ubuntu",
                "Chintoo connect me to cobra ubuntu", "Chintuish switch to mac", "Hey Chintu switch to mac")) {
            command(text, VoiceCommand.Kind.TASK, null);
        }
        for (String text : new String[]{null, "", "  !!! "}) {
            try { VoiceCommand.parse(text); throw new AssertionError("Empty speech must be rejected"); }
            catch (IllegalArgumentException expected) { assertions++; }
        }

        DestinationMatcher.Destination cobra = new DestinationMatcher.Destination("ubuntu", "Cobra Ubuntu", " cobra, linux desktop, , COBRA-UBUNTU ");
        DestinationMatcher.Destination mac = new DestinationMatcher.Destination("mac", "Mac Studio", "Mac, apple desktop");
        List<DestinationMatcher.Destination> saved = Arrays.asList(cobra, mac);
        match("COBRA—UBUNTU!", saved, DestinationMatcher.Status.MATCHED, "ubuntu");
        match("linux desktop", saved, DestinationMatcher.Status.MATCHED, "ubuntu");
        match("my mac", saved, DestinationMatcher.Status.MATCHED, "mac");
        match("apple desktop", saved, DestinationMatcher.Status.MATCHED, "mac");
        match("mac", saved, DestinationMatcher.Status.MATCHED, "mac");
        for (String name : new String[]{"cobra ubunto", "cobra ubun two", "mack", "apple", "mac studio extra", "", null}) {
            match(name, saved, DestinationMatcher.Status.NOT_FOUND, null);
        }
        DestinationMatcher.Destination other = new DestinationMatcher.Destination("other", "Other Host", "cobra ubuntu, mac");
        match("cobra ubuntu", Arrays.asList(cobra, other), DestinationMatcher.Status.AMBIGUOUS, null);
        match("my mac", Arrays.asList(mac, other), DestinationMatcher.Status.AMBIGUOUS, null);
        match("cobra ubuntu", Arrays.asList(cobra, cobra), DestinationMatcher.Status.AMBIGUOUS, null);

        DestinationMatcher.Destination literalMyMac = new DestinationMatcher.Destination("literal", "Travel Host", "my mac");
        match("my mac", Arrays.asList(mac, literalMyMac), DestinationMatcher.Status.MATCHED, "literal");
        DestinationMatcher.Destination literalCollision = new DestinationMatcher.Destination("collision", "MY MAC", "");
        match("my mac", Arrays.asList(mac, literalMyMac, literalCollision), DestinationMatcher.Status.AMBIGUOUS, null);
        match("cobra ubuntu", Collections.emptyList(), DestinationMatcher.Status.NOT_FOUND, null);

        // A new chat can name its model; tags, notes and note endings.
        VoiceCommand sonnet = VoiceCommand.parse("Chintu, new chat in aiui with Sonnet");
        check(sonnet.kind() == VoiceCommand.Kind.NEW_CONVERSATION && "aiui".equals(sonnet.folderName())
                && "sonnet".equals(sonnet.modelFamily()), "Folder and model");
        VoiceCommand haiku = VoiceCommand.parse("Chintu new chat using haiku 5 5");
        check(haiku.folderName() == null && "haiku".equals(haiku.modelFamily()), "Model without folder");
        check(VoiceCommand.parse("Chintu, new chat in Downloads").modelFamily() == null, "No model named");
        command("Chintu new chat with gpt", VoiceCommand.Kind.UNKNOWN_COMMAND, null);
        command("New chat with sonnet", VoiceCommand.Kind.TASK, null);
        command("Chintu, tag this release", VoiceCommand.Kind.TAG_CONVERSATION, "release");
        command("Chintu tag this chat as 1byz launch", VoiceCommand.Kind.TAG_CONVERSATION, "1byz-launch");
        command("Chintu tag it research", VoiceCommand.Kind.TAG_CONVERSATION, "research");
        command("Chintu tag this", VoiceCommand.Kind.UNKNOWN_COMMAND, null);
        command("Tag this release", VoiceCommand.Kind.TASK, null);
        command("Chintu, new note", VoiceCommand.Kind.NEW_NOTE, null);
        command("Chintu take a note", VoiceCommand.Kind.NEW_NOTE, null);
        command("Chintu, new note called standup", VoiceCommand.Kind.NEW_NOTE, "standup");
        command("Chintu start a new note about the trip", VoiceCommand.Kind.NEW_NOTE, "the trip");
        command("Chintu continue note standup", VoiceCommand.Kind.CONTINUE_NOTE, "standup");
        command("Chintu, continue my note called groceries", VoiceCommand.Kind.CONTINUE_NOTE, "groceries");
        command("Chintu continue the standup note", VoiceCommand.Kind.CONTINUE_NOTE, "standup");
        command("Chintu reopen the note", VoiceCommand.Kind.CONTINUE_NOTE, null);
        command("Chintu, finish note", VoiceCommand.Kind.FINISH_NOTE, null);
        command("Chintu save my note", VoiceCommand.Kind.FINISH_NOTE, null);
        command("Take a note", VoiceCommand.Kind.TASK, null);
        command("Continue the refactor", VoiceCommand.Kind.TASK, null);
        check("".equals(VoiceCommand.noteEnding("Chintu")), "The name alone ends dictation");
        check("".equals(VoiceCommand.noteEnding("finish note")), "Finish phrase alone");
        check("".equals(VoiceCommand.noteEnding("Chintu, save the note.")), "Prefixed finish phrase");
        check("Buy milk".equals(VoiceCommand.noteEnding("Buy milk, finish note")), "Words before the ending are kept");
        check("Call Ravi at ten".equals(VoiceCommand.noteEnding("Call Ravi at ten Chintu finish the note")), "Name before the ending");
        check(VoiceCommand.noteEnding("we should finish the note app") == null, "Ordinary dictation continues");
        check(VoiceCommand.noteEnding("Chintu is great") == null, "The name mid-sentence is dictation");

        // Never let the Android device locale change reserved keyword/name casing.
        Locale original = Locale.getDefault();
        try {
            Locale.setDefault(Locale.forLanguageTag("tr-TR"));
            command("CHINTU CONNECT ME TO LINUX DESKTOP", VoiceCommand.Kind.SWITCH_DESTINATION, "linux desktop");
            match("LINUX DESKTOP", saved, DestinationMatcher.Status.MATCHED, "ubuntu");
        } finally {
            Locale.setDefault(original);
        }
        System.out.println("VoiceCommandTest: " + assertions + " assertions passed; exact commands, aliases, ambiguity, homonyms and ordinary tasks");
    }
}
