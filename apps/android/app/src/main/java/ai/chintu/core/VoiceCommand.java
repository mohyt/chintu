package ai.chintu.core;

import java.text.Normalizer;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Parses the reserved Chintu command prefix without interpreting ordinary task text.
 * "Chintu, new chat [in FOLDER] [with MODEL]" starts a fresh conversation (a new agent session), optionally in a
 * named folder and with a named model; "Chintu, tag this NAME" tags the current one. Notes: "Chintu, new note
 * [called TITLE]", "Chintu, continue note TITLE" and "Chintu, finish note".
 */
public final class VoiceCommand {
    public enum Kind { TASK, SWITCH_DESTINATION, NEW_CONVERSATION, TAG_CONVERSATION, NEW_NOTE, CONTINUE_NOTE, FINISH_NOTE,
        APP_ACTION, UNKNOWN_COMMAND }

    private static final Pattern NEW_CONVERSATION = Pattern.compile(
            "^(?:start (?:a )?)?new (?:chat|conversation|session)(?: (?:in|inside|at|for) (?:the |my )?(.+?))?$");
    /** "... with sonnet", "... using haiku 5 5": the model family, at the end of a new-chat command. */
    private static final Pattern MODEL_SUFFIX = Pattern.compile(" (?:with|using) (opus|sonnet|haiku)(?: [0-9]+(?: [0-9]+)?)?$");
    private static final Pattern TAG = Pattern.compile("^tag (?:this|it)(?: (?:chat|conversation))?(?: as)? (.+)$");
    private static final Pattern NEW_NOTE = Pattern.compile(
            "^(?:new note|take a note|start (?:a )?(?:new )?note)(?: (?:called|titled|named|about|for) (.+))?$");
    private static final Pattern CONTINUE_NOTE = Pattern.compile(
            "^(?:continue|reopen) (?:(?:the|my) )?note(?: (?:called|titled|named) )?(?: ?(.+))?$");
    private static final Pattern CONTINUE_NAMED_NOTE = Pattern.compile("^continue (?:the|my) (.+) note$");
    private static final java.util.Set<String> FINISH_NOTE = java.util.Set.of("finish note", "finish the note",
            "finish my note", "stop note", "stop the note", "save note", "save the note", "save my note", "end note",
            "end the note");
    /** Saying the name alone while dictating is the way back to the assistant: it finishes the note. */
    private static final java.util.Set<String> LEAVE_NOTE = java.util.Set.of("chintu", "chintu stop", "chintu done",
            "chintu exit", "chintu that s it", "chintu thats it", "okay chintu", "ok chintu", "hey chintu");

    private final Kind kind;
    private final String destinationName;
    private final String folderName;
    private final String utterance;
    private final String modelFamily;
    private final AppAction appAction;

    private VoiceCommand(Kind kind, String destinationName, String folderName, String utterance) {
        this(kind, destinationName, folderName, utterance, null);
    }

    private VoiceCommand(Kind kind, String destinationName, String folderName, String utterance, String modelFamily) {
        this(kind, destinationName, folderName, utterance, modelFamily, null);
    }

    private VoiceCommand(Kind kind, String destinationName, String folderName, String utterance, String modelFamily,
            AppAction appAction) {
        this.kind = kind;
        this.destinationName = destinationName;
        this.folderName = folderName;
        this.utterance = utterance;
        this.modelFamily = modelFamily;
        this.appAction = appAction;
    }

    public Kind kind() { return kind; }
    /** The computer for SWITCH_DESTINATION, the tag for TAG_CONVERSATION, the title (or null) for NEW_NOTE and CONTINUE_NOTE. */
    public String destinationName() { return destinationName; }
    /** For NEW_CONVERSATION: the spoken folder, without a trailing "folder"/"directory"; null for the current one. */
    public String folderName() { return folderName; }
    /** For NEW_CONVERSATION: "opus", "sonnet" or "haiku" when a model was named, else null. */
    public String modelFamily() { return modelFamily; }
    /** For APP_ACTION: what the app should do. */
    public AppAction appAction() { return appAction; }
    public String utterance() { return utterance; }

    /** Case and punctuation normalization for exact command/name comparison only. */
    public static String normalize(String value) {
        if (value == null) return "";
        return Normalizer.normalize(value, Normalizer.Form.NFKC)
                .toLowerCase(Locale.ROOT)
                .replaceAll("[\\p{P}\\p{S}\\p{Z}\\s]+", " ")
                .trim();
    }

    /**
     * Dictation that ends the note: null when {@code utterance} does not; otherwise the words dictated before the ending
     * (possibly empty), from the original text so punctuation and case survive. Recognisers often run the last sentence
     * and "finish note" together, so the phrase counts at the end of an utterance, optionally after "Chintu".
     */
    public static String noteEnding(String utterance) {
        String text = normalize(utterance);
        if (text.isEmpty()) return null;
        String bare = text.startsWith("chintu ") ? text.substring("chintu ".length()) : text;
        if (LEAVE_NOTE.contains(text) || FINISH_NOTE.contains(bare)) return "";
        String[] words = text.split(" ");
        for (int take = Math.min(3, words.length - 1); take >= 2; take--) {
            String tail = String.join(" ", java.util.Arrays.copyOfRange(words, words.length - take, words.length));
            if (!FINISH_NOTE.contains(tail)) continue;
            boolean named = words.length - take - 1 >= 0 && words[words.length - take - 1].equals("chintu");
            int keep = words.length - take - (named ? 1 : 0);
            String[] original = utterance.trim().split("\\s+");
            if (original.length != words.length) return String.join(" ", java.util.Arrays.copyOfRange(words, 0, keep));
            return String.join(" ", java.util.Arrays.copyOfRange(original, 0, keep)).replaceAll("[\\s,;:.]+$", "");
        }
        return null;
    }

    public static VoiceCommand parse(String utterance) {
        String text = normalize(utterance);
        if (text.isEmpty()) throw new IllegalArgumentException("Empty voice instruction");
        if (!text.equals("chintu") && !text.startsWith("chintu ")) {
            return new VoiceCommand(Kind.TASK, null, null, utterance);
        }
        String body = text.equals("chintu") ? "" : text.substring("chintu ".length());
        if (body.equals("start over")) return new VoiceCommand(Kind.NEW_CONVERSATION, null, null, utterance);
        String model = null, chat = body;
        Matcher named = MODEL_SUFFIX.matcher(body);
        if (named.find() && NEW_CONVERSATION.matcher(body.substring(0, named.start())).matches()) {
            model = named.group(1);
            chat = body.substring(0, named.start());
        }
        Matcher fresh = NEW_CONVERSATION.matcher(chat);
        if (fresh.matches()) {
            String folder = fresh.group(1) == null ? null : fresh.group(1).replaceAll(" (?:folder|directory)$", "");
            if (folder != null && (folder.isEmpty() || folder.equals("folder") || folder.equals("directory"))) {
                return new VoiceCommand(Kind.UNKNOWN_COMMAND, null, null, utterance);
            }
            return new VoiceCommand(Kind.NEW_CONVERSATION, null, folder, utterance, model);
        }
        Matcher tag = TAG.matcher(body);
        if (tag.matches()) {
            String name = tag.group(1).trim().replace(' ', '-');
            return name.matches("[a-z0-9][a-z0-9-]{0,31}")
                    ? new VoiceCommand(Kind.TAG_CONVERSATION, name, null, utterance)
                    : new VoiceCommand(Kind.UNKNOWN_COMMAND, null, null, utterance);
        }
        if (FINISH_NOTE.contains(body)) return new VoiceCommand(Kind.FINISH_NOTE, null, null, utterance);
        Matcher note = NEW_NOTE.matcher(body);
        if (note.matches()) return new VoiceCommand(Kind.NEW_NOTE, note.group(1), null, utterance);
        Matcher again = CONTINUE_NAMED_NOTE.matcher(body);
        if (!again.matches()) again = CONTINUE_NOTE.matcher(body);
        if (again.matches()) {
            String title = again.group(1) == null || again.group(1).isBlank() ? null : again.group(1).trim();
            return new VoiceCommand(Kind.CONTINUE_NOTE, title, null, utterance);
        }
        AppAction action = AppAction.fromVoice(body);
        if (action != null) return new VoiceCommand(Kind.APP_ACTION, null, null, utterance, null, action);
        String target = null;
        // Longest prefix first, so optional "to" cannot become a missing target.
        if (body.startsWith("connect me to ")) {
            target = body.substring("connect me to ".length());
        } else if (!body.equals("connect me to") && body.startsWith("connect me ")) {
            target = body.substring("connect me ".length());
        } else if (body.startsWith("switch to ")) {
            target = body.substring("switch to ".length());
        }
        if (target == null || target.isEmpty()) {
            return new VoiceCommand(Kind.UNKNOWN_COMMAND, null, null, utterance);
        }
        return new VoiceCommand(Kind.SWITCH_DESTINATION, target, null, utterance);
    }
}
