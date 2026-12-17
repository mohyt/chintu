package ai.chintu.core;

/**
 * When Chintu asks "continue this conversation or start a new one?". A conversation never
 * times out; these rules only decide when to check with the owner before continuing it.
 */
public final class ConversationPolicy {
    /** Opening the app or the wake word asks only if the conversation has been quiet this long. */
    public static final long ASK_ON_OPEN_AFTER_MILLIS = 10L * 60L * 1000L;
    /** An instruction after this long a gap is held until the owner confirms the conversation. */
    public static final long GAP_MILLIS = 2L * 60L * 60L * 1000L;

    private ConversationPolicy() {}

    /** On app open or wake word: ask once if a conversation is open and was not just in use. */
    public static boolean askOnOpen(String conversationId, long lastActivityMillis, long nowMillis, boolean alreadyAsked) {
        if (alreadyAsked || conversationId == null || conversationId.isEmpty()) return false;
        return lastActivityMillis <= 0 || nowMillis - lastActivityMillis >= ASK_ON_OPEN_AFTER_MILLIS;
    }

    /** Before sending: hold the instruction and ask if the conversation has been idle for the gap. */
    public static boolean askBeforeSend(String conversationId, long lastActivityMillis, long nowMillis, boolean confirmedSinceGap) {
        if (confirmedSinceGap || conversationId == null || conversationId.isEmpty()) return false;
        // An unknown or future timestamp means we can't tell; asking is the safe side.
        return lastActivityMillis <= 0 || nowMillis < lastActivityMillis || nowMillis - lastActivityMillis >= GAP_MILLIS;
    }
}
