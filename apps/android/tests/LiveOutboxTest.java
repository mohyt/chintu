import ai.chintu.core.LiveOutbox;

public final class LiveOutboxTest {
    static void check(boolean value, String message) { if (!value) throw new AssertionError(message); }

    public static void main(String[] args) {
        LiveOutbox box = new LiveOutbox();
        box.heard("", false);
        check(box.take() == null, "silence sends nothing");
        box.heard("open", false);
        LiveOutbox.Message first = box.take();
        check(first.text().equals("open") && first.utterance() == 1 && first.seq() == 1, "the first words go at once");
        check(box.take() == null, "one at a time");
        box.heard("open the", false); box.heard("open the files", false); box.heard("open the files", false);
        box.failed();
        check(box.take().equals(first), "a lost message is sent again");
        box.sent(first);
        LiveOutbox.Message second = box.take();
        check(second.text().equals("open the files") && second.seq() == 3, "only the newest growing words wait");
        box.heard("Open the files.", true);
        box.heard("then", false);
        box.sent(second);
        LiveOutbox.Message end = box.take();
        check(end.isFinal() && end.utterance() == 1, "the end of an utterance is kept");
        box.sent(end);
        check(box.take().utterance() == 2, "the next words are a new utterance");
        box.failed();
        box.end(); box.heard("late", false);
        LiveOutbox.Message then = box.take();
        check(then.text().equals("then") && then.isFinal(), "ending keeps the last words");
        box.sent(then);
        LiveOutbox.Message over = box.take();
        check(over.end() && !box.finished(), "the end comes last");
        box.sent(over);
        check(box.finished() && box.take() == null, "then it is over");
        System.out.println("PASS: live words outbox");
    }
}
