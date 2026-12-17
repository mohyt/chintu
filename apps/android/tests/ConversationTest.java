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
        System.out.println("ConversationTest: " + assertions + " assertions passed; resume policy and answers");
    }
}
