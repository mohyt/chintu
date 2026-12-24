import ai.chintu.core.AppAction;
import ai.chintu.core.VoiceCommand;

public final class AppActionTest {
    private static int checks = 0;
    private static void check(boolean ok, String what) { checks++; if (!ok) throw new AssertionError(what); }
    private static void said(String words, AppAction.Kind kind, String value) {
        VoiceCommand command = VoiceCommand.parse(words);
        check(command.kind() == VoiceCommand.Kind.APP_ACTION, words + " -> " + command.kind());
        check(command.appAction().kind() == kind && java.util.Objects.equals(command.appAction().value(), value), words);
    }

    public static void main(String[] args) {
        said("Chintu, quiet mode on", AppAction.Kind.QUIET_MODE, "on");
        said("Chintu, turn off quiet mode.", AppAction.Kind.QUIET_MODE, "off");
        said("Chintu, read that again", AppAction.Kind.READ_AGAIN, null);
        said("Chintu, switch to develop mode", AppAction.Kind.SET_PROFILE, "develop");
        said("Chintu, go back to read-only", AppAction.Kind.SET_PROFILE, "inspect");
        said("Chintu, use full access", AppAction.Kind.SET_PROFILE, "desktop");
        // Computers keep their names, and ordinary words stay a task.
        check(VoiceCommand.parse("Chintu, switch to desktop").kind() == VoiceCommand.Kind.SWITCH_DESTINATION, "desktop computer");
        check(VoiceCommand.parse("Chintu, switch to my Mac").kind() == VoiceCommand.Kind.SWITCH_DESTINATION, "mac");
        check(VoiceCommand.parse("quiet mode on").kind() == VoiceCommand.Kind.TASK, "no prefix");
        check(VoiceCommand.parse("Chintu, take a note").kind() == VoiceCommand.Kind.NEW_NOTE, "note");

        check(AppAction.fromAgent("start_note", null).value() == null, "untitled note");
        check(AppAction.fromAgent("switch_computer", "Cobra").value().equals("Cobra"), "computer");
        check(AppAction.fromAgent("approve", "yes") == null, "unknown action");
        check(AppAction.fromAgent(null, null) == null, "no action");
        check(AppAction.fromAgent("quiet_mode", "maybe") == null, "bad toggle");
        check(AppAction.fromAgent("set_profile", "root") == null, "unknown profile");
        check(AppAction.fromAgent("switch_computer", " ") == null, "no computer");
        check(AppAction.fromAgent("start_note", "x".repeat(201)) == null, "long title");

        check(AppAction.widens("inspect", "develop") && AppAction.widens("develop", "desktop"), "more access");
        check(AppAction.widens(null, "inspect") && AppAction.widens("other", "inspect"), "unknown current asks");
        check(!AppAction.widens("desktop", "inspect") && !AppAction.widens("develop", "develop"), "less or same");
        System.out.println("PASS: " + checks + " app action checks");
    }
}
