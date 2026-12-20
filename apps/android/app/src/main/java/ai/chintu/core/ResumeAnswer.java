package ai.chintu.core;

import java.util.Arrays;
import java.util.List;

/** Understands the owner's spoken or typed answer to a question Chintu asks before it sends. */
public final class ResumeAnswer {
    public enum Question { CONTINUE_OR_NEW, RECAP_OR_FRESH, CHECK_INTERRUPTED }
    public enum Answer { CONTINUE, NEW, RECAP, FRESH, LATER, OTHER }

    private static final List<String> NEW = Arrays.asList("new", "start new", "new chat", "new conversation", "start over",
            "start a new one", "a new one", "new one", "no", "nope", "different");
    private static final List<String> CONTINUE = Arrays.asList("continue", "yes", "yeah", "yep", "resume", "carry on",
            "go on", "same", "same one", "keep going", "sure", "ok", "okay");
    private static final List<String> RECAP = Arrays.asList("recap", "summary", "summarise", "summarize", "with a recap",
            "with summary", "with a summary", "yes", "yeah", "continue", "ok", "okay");
    private static final List<String> FRESH = Arrays.asList("fresh", "start fresh", "no", "no recap", "without", "without recap",
            "new", "clean", "from scratch");

    private static final List<String> CHECKED = Arrays.asList("continue", "checked", "i checked", "i checked it", "i have checked",
            "i have checked it", "i ve checked", "i ve checked it", "checked continue", "check and continue", "carry on", "go on", "go ahead", "yes", "yeah", "yep");
    private static final List<String> LATER = Arrays.asList("not yet", "later", "no", "nope", "wait", "stop", "cancel", "not now");

    private ResumeAnswer() {}

    /**
     * Matches whole short answers only. Anything else, including "continue the refactor" or "new chat in 1byz",
     * is OTHER, so a real instruction or command is never swallowed by the question.
     */
    public static Answer parse(Question question, String text) {
        String said = VoiceCommand.normalize(text);
        if (said.startsWith("chintu ")) said = said.substring("chintu ".length());
        if (said.endsWith(" please")) said = said.substring(0, said.length() - " please".length());
        if (said.startsWith("please ")) said = said.substring("please ".length());
        if (question == Question.RECAP_OR_FRESH) {
            if (FRESH.contains(said)) return Answer.FRESH;
            if (RECAP.contains(said)) return Answer.RECAP;
            return Answer.OTHER;
        }
        if (question == Question.CHECK_INTERRUPTED) {
            if (LATER.contains(said)) return Answer.LATER;
            return CHECKED.contains(said) ? Answer.CONTINUE : Answer.OTHER;
        }
        if (NEW.contains(said)) return Answer.NEW;
        if (CONTINUE.contains(said)) return Answer.CONTINUE;
        return Answer.OTHER;
    }
}
