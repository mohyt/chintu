package ai.chintu.core;

import java.util.ArrayDeque;

/**
 * What the owner says in live mode, on its way to the computer: one message at a time, in order. Words still growing
 * replace the ones not sent yet, so a slow connection never falls behind; the end of an utterance is never dropped.
 */
public final class LiveOutbox {
    /** Plain class rather than a record for older Android runtimes. */
    public static final class Message {
        private final int utterance, seq;
        private final String text;
        private final boolean isFinal, end;

        Message(int utterance, int seq, String text, boolean isFinal, boolean end) {
            this.utterance = utterance; this.seq = seq; this.text = text; this.isFinal = isFinal; this.end = end;
        }

        public int utterance() { return utterance; }
        public int seq() { return seq; }
        public String text() { return text; }
        public boolean isFinal() { return isFinal; }
        public boolean end() { return end; }
    }

    private static final int MAX_TEXT = 4000;
    private final ArrayDeque<Message> waiting = new ArrayDeque<>();
    private int utterance = 1, seq = 0;
    private String last = "";
    private boolean ended, sending;

    /** The whole utterance so far. */
    public synchronized void heard(String text, boolean isFinal) {
        String words = text == null ? "" : text.trim();
        if (words.length() > MAX_TEXT) words = words.substring(0, MAX_TEXT);
        if (ended || (words.isEmpty() && last.isEmpty()) || (!isFinal && words.equals(last))) return;
        if (words.isEmpty()) words = last;
        put(new Message(utterance, ++seq, words, isFinal, false));
        last = words;
        if (isFinal) next();
    }

    public synchronized void end() {
        if (ended) return;
        if (!last.isEmpty()) heard(last, true);
        put(new Message(utterance, ++seq, "", false, true));
        ended = true;
    }

    /** The message to send now, or null while one is on its way or nothing waits. Call {@link #sent} or {@link #failed} after it. */
    public synchronized Message take() {
        if (sending || waiting.isEmpty()) return null;
        sending = true;
        return waiting.peekFirst();
    }

    public synchronized void sent(Message message) { waiting.remove(message); sending = false; }

    /** The computer ignores a repeated message, so it is safe to send it again. */
    public synchronized void failed() { sending = false; }

    public synchronized boolean finished() { return ended && waiting.isEmpty(); }

    private void next() { utterance++; seq = 0; last = ""; }

    private void put(Message message) {
        Message before = waiting.peekLast();
        boolean onItsWay = sending && waiting.size() == 1;
        if (before != null && !onItsWay && before.utterance() == message.utterance() && !before.isFinal() && !message.end()) waiting.removeLast();
        waiting.addLast(message);
    }
}
