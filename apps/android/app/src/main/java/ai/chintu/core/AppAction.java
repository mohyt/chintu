package ai.chintu.core;

import java.util.Locale;

/**
 * Something the app itself does, asked for by voice ("Chintu, quiet mode on") or suggested by the agent with its reply.
 * This is the phone's own allow-list: a name or value that is not here is ignored, whatever the computer sent.
 */
public final class AppAction {
    public enum Kind { START_NOTE, NEW_CHAT, QUIET_MODE, READ_ALOUD, SWITCH_COMPUTER, SET_PROFILE, READ_AGAIN }

    private final Kind kind;
    private final String value;

    private AppAction(Kind kind, String value) { this.kind = kind; this.value = value; }

    public Kind kind() { return kind; }
    /** The note title (or null), "on" or "off", the computer's name, or the profile. */
    public String value() { return value; }
    public boolean on() { return "on".equals(value); }

    /** One entry of a result's app_actions, or null when this app does not do that. */
    public static AppAction fromAgent(String action, String value) {
        if (action == null) return null;
        String text = value == null ? "" : value.trim();
        if (text.length() > 200) return null;
        switch (action) {
            case "start_note": return new AppAction(Kind.START_NOTE, text.isEmpty() ? null : text);
            case "new_chat": return new AppAction(Kind.NEW_CHAT, null);
            case "quiet_mode": return toggle(Kind.QUIET_MODE, text);
            case "read_aloud": return toggle(Kind.READ_ALOUD, text);
            case "switch_computer": return text.isEmpty() ? null : new AppAction(Kind.SWITCH_COMPUTER, text);
            case "set_profile": return rank(text) < 0 ? null : new AppAction(Kind.SET_PROFILE, text);
            default: return null;
        }
    }

    private static AppAction toggle(Kind kind, String value) {
        return value.equals("on") || value.equals("off") ? new AppAction(kind, value) : null;
    }

    /** The words after "Chintu", normalised; null when they are not one of these commands. */
    static AppAction fromVoice(String body) {
        switch (body) {
            case "quiet mode": case "quiet mode on": case "turn on quiet mode": case "turn quiet mode on": case "be quiet":
                return new AppAction(Kind.QUIET_MODE, "on");
            case "quiet mode off": case "turn off quiet mode": case "turn quiet mode off": case "stop quiet mode":
                return new AppAction(Kind.QUIET_MODE, "off");
            case "read replies aloud": case "read aloud on": case "turn on read aloud":
                return new AppAction(Kind.READ_ALOUD, "on");
            case "stop reading replies": case "read aloud off": case "turn off read aloud":
                return new AppAction(Kind.READ_ALOUD, "off");
            case "read that again": case "say that again": case "repeat that": case "read it again":
                return new AppAction(Kind.READ_AGAIN, null);
            default: break;
        }
        String mode = body.replaceAll("^(?:switch to|go back to|go to|use) (?:the )?", "");
        if (mode.equals(body)) return null;
        switch (mode.replaceAll(" (?:mode|profile|access|permission)$", "").toLowerCase(Locale.ROOT)) {
            case "read only": case "inspect": return new AppAction(Kind.SET_PROFILE, "inspect");
            case "read and write": case "develop": return new AppAction(Kind.SET_PROFILE, "develop");
            // "switch to desktop" alone may name a computer, so Full access needs its own words.
            case "full": return mode.equals("full access") ? new AppAction(Kind.SET_PROFILE, "desktop") : null;
            default: return null;
        }
    }

    private static int rank(String profile) {
        if ("inspect".equals(profile)) return 0;
        if ("develop".equals(profile)) return 1;
        return "desktop".equals(profile) ? 2 : -1;
    }

    /** Whether the owner must say yes: true unless {@code wanted} allows no more than {@code current}. */
    public static boolean widens(String current, String wanted) {
        return current == null || rank(current) < 0 || rank(wanted) > rank(current);
    }
}
