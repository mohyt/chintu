import ai.chintu.core.ChatLabels;
import ai.chintu.core.ConversationPolicy;
import ai.chintu.core.ResumeAnswer;
import ai.chintu.core.ResumeAnswer.Answer;
import ai.chintu.core.ResumeAnswer.Question;

/** When Chintu asks "continue or start new?", and how short spoken or typed answers are understood. */
public final class ConversationTest {
    private static int assertions;
    private static void check(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }
    private static void answer(Question question, String text, Answer expected) {
        check(ResumeAnswer.parse(question, text) == expected, question + " / " + text + " -> " + ResumeAnswer.parse(question, text));
    }

    public static void main(String[] args) {
        String id = "22222222-2222-4222-8222-222222222222";
        long now = 1_800_000_000_000L, minute = 60_000L, hour = 60 * minute;
        check(!ConversationPolicy.askOnOpen(id, now - 5 * minute, now, false), "Recently used: no question on open");
        check(ConversationPolicy.askOnOpen(id, now - 10 * minute, now, false), "Quiet ten minutes: ask on open");
        check(!ConversationPolicy.askOnOpen(id, now - hour, now, true), "Asked once per foreground");
        check(!ConversationPolicy.askOnOpen(null, now - hour, now, false), "No conversation, nothing to ask");
        check(ConversationPolicy.askOnOpen(id, 0, now, false), "Unknown activity: ask");
        check(!ConversationPolicy.askBeforeSend(id, now - hour, now, false), "One hour: just send");
        check(ConversationPolicy.askBeforeSend(id, now - 2 * hour, now, false), "Two hours: hold and ask");
        check(!ConversationPolicy.askBeforeSend(id, now - 3 * hour, now, true), "Confirmed since the gap");
        check(ConversationPolicy.askBeforeSend(id, now + hour, now, false), "A future stamp is unknown: ask");
        check(!ConversationPolicy.askBeforeSend("", now - 3 * hour, now, false), "A new chat has nothing to resume");

        answer(Question.CONTINUE_OR_NEW, "Continue", Answer.CONTINUE);
        answer(Question.CONTINUE_OR_NEW, "yes please", Answer.CONTINUE);
        answer(Question.CONTINUE_OR_NEW, "Chintu, carry on.", Answer.CONTINUE);
        answer(Question.CONTINUE_OR_NEW, "new", Answer.NEW);
        answer(Question.CONTINUE_OR_NEW, "start a new one", Answer.NEW);
        answer(Question.CONTINUE_OR_NEW, "continue the refactor", Answer.OTHER);
        answer(Question.CONTINUE_OR_NEW, "new chat in 1byz", Answer.OTHER);
        answer(Question.RECAP_OR_FRESH, "recap", Answer.RECAP);
        answer(Question.RECAP_OR_FRESH, "with a summary", Answer.RECAP);
        answer(Question.RECAP_OR_FRESH, "yes", Answer.RECAP);
        answer(Question.RECAP_OR_FRESH, "fresh", Answer.FRESH);
        answer(Question.RECAP_OR_FRESH, "start fresh", Answer.FRESH);
        answer(Question.RECAP_OR_FRESH, "no recap", Answer.FRESH);
        answer(Question.RECAP_OR_FRESH, "recap the meeting notes", Answer.OTHER);
        answer(Question.CHECK_INTERRUPTED, "Checked, continue.", Answer.CONTINUE);
        answer(Question.CHECK_INTERRUPTED, "I've checked it", Answer.CONTINUE);
        answer(Question.CHECK_INTERRUPTED, "not yet", Answer.LATER);
        answer(Question.CHECK_INTERRUPTED, "check the tests", Answer.OTHER);
        answer(Question.CHECK_INTERRUPTED, "ok", Answer.OTHER);
        // Labels: tags, models, permissions and gateway versions.
        check(ChatLabels.tagName("  1byz Launch!! ").equals("1byz-launch"), "Tag words joined");
        check(ChatLabels.tagName("--").isEmpty() && ChatLabels.tagName(null).isEmpty(), "Nothing left");
        check(ChatLabels.tagName("a".repeat(31) + " b").equals("a".repeat(31)), "Trimmed to 32 without a trailing hyphen");
        check(ChatLabels.tagName("İstanbul").equals("i-stanbul"), "Locale-independent lowercase");
        check(ChatLabels.modelName("claude-sonnet-5-5").equals("Sonnet 5.5"), "Model label");
        check(ChatLabels.modelName("gpt-5").equals("gpt-5"), "Other model shown as is");
        java.util.List<String> models = java.util.List.of("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5");
        check("claude-haiku-5-5".equals(ChatLabels.modelForFamily(models, "haiku")), "Family match");
        check(ChatLabels.modelForFamily(models, "son") == null, "Whole family name only");
        check(ChatLabels.modelForFamily(java.util.List.of(), "opus") == null, "No models offered");
        check(ChatLabels.profileName("desktop").equals("Full access") && ChatLabels.profileName("screen").equals("Screen control") && ChatLabels.profileName("x").equals("x"), "Profiles");
        check(ChatLabels.apiAtLeast("1.1.0", "1.1.0") && ChatLabels.apiAtLeast("1.10.0", "1.2.0"), "Numeric compare");
        check(ChatLabels.apiAtLeast("2.0.0-rc1", "1.1.0"), "Suffix ignored");
        check(!ChatLabels.apiAtLeast("1.0.0", "1.1.0") && !ChatLabels.apiAtLeast(null, "1.1.0") && !ChatLabels.apiAtLeast("new", "1.1.0"),
                "Older, missing or malformed");
        System.out.println("ConversationTest: " + assertions + " assertions passed; resume policy and answers");
    }
}
