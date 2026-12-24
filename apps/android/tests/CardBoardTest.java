import ai.chintu.core.CardBoard;
import ai.chintu.core.CardBoard.Column;
import ai.chintu.core.CardBoard.Entry;
import ai.chintu.core.CardBoard.Group;
import ai.chintu.core.CardPhrase;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public final class CardBoardTest {
    private static int assertions;

    private static void check(boolean condition, String message) {
        assertions++;
        if (!condition) throw new AssertionError(message);
    }

    private static Entry card(String id, String status, String day) {
        return new Entry(id, "Card " + id, "task", status, "owner", false, day);
    }

    private static void phrase(String said, String title, boolean agent, boolean reminder) {
        CardPhrase parsed = CardPhrase.parse(said);
        check(parsed != null, "Expected a card phrase: " + said);
        check(parsed.title().equals(title), "Wrong title for \"" + said + "\": " + parsed.title());
        check(parsed.assignToAgent() == agent, "Wrong assignment: " + said);
        check(parsed.reminder() == reminder, "Wrong reminder flag: " + said);
        check(parsed.label().equals("task"), "Phase-1 voice cards are task cards: " + said);
    }

    public static void main(String[] args) {
        // Columns: waiting first, claimed and running together, unknown statuses left out.
        List<Entry> cards = Arrays.asList(card("a", "backlog", "2026-12-20"), card("b", "waiting", "2026-12-21"),
                card("c", "running", "2026-12-21"), card("d", "claimed", "2026-12-21"), card("e", "done", "2026-12-21"),
                card("f", "done", "2026-12-19"), card("g", "review", "2026-12-21"), card("h", "failed", "2026-12-21"),
                card("i", "archived", "2026-12-21"));
        Map<String, Integer> counts = new HashMap<>();
        counts.put("backlog", 3); counts.put("waiting", 1); counts.put("running", 1); counts.put("claimed", 1);
        counts.put("review", 1); counts.put("done", 7); counts.put("failed", 1);
        List<Group> groups = CardBoard.group(cards, counts, "2026-12-21");
        check(groups.size() == 6, "Six sections");
        Column[] order = {Column.WAITING, Column.REVIEW, Column.RUNNING, Column.BACKLOG, Column.DONE_TODAY, Column.FAILED};
        for (int i = 0; i < order.length; i++) check(groups.get(i).column() == order[i], "Section order at " + i);
        check(groups.get(0).cards().size() == 1 && groups.get(0).cards().get(0).id().equals("b"), "Waiting holds b");
        check(groups.get(2).cards().size() == 2 && groups.get(2).count() == 2, "Running holds claimed and running");
        check(groups.get(3).count() == 3 && groups.get(3).cards().size() == 1, "Backlog count comes from the whole board");
        check(groups.get(4).cards().size() == 1 && groups.get(4).cards().get(0).id().equals("e"), "Done today only");
        check(groups.get(4).count() == 1, "Done today counts today's cards, not all done");
        check(CardBoard.column("archived") == null, "Unknown status has no column");
        check(CardBoard.group(cards, null, null).get(4).cards().isEmpty(), "No today, no done rows");
        check(CardBoard.sourceName("conversation").equals("from a chat"), "Source names");
        check(CardBoard.sourceName("template").equals("recurring"), "Template source");

        // Forms.
        check(CardBoard.splitList(" example-org/api, example-org/web ,,example-org/api\nexample-org/cli ")
                .equals(Arrays.asList("example-org/api", "example-org/web", "example-org/cli")), "List fields split and dedupe");
        check(CardBoard.splitList(null).isEmpty() && CardBoard.splitList(" , ").isEmpty(), "Empty list fields");
        check(CardBoard.validDay("") && CardBoard.validDay("2026-12-31") && CardBoard.validDay("2028-02-29"), "Valid days");
        for (String bad : Arrays.asList("2026-02-30", "2026-13-01", "26-12-01", "2026-12-1", "tomorrow", "2027-02-29")) {
            check(!CardBoard.validDay(bad), "Invalid day accepted: " + bad);
        }
        check(!CardBoard.canAssign("person") && CardBoard.canAssign("agent") && CardBoard.canAssign("either"), "Assignable labels");
        check(CardBoard.assignByDefault("agent") && !CardBoard.assignByDefault("either"), "Default tick");

        // Decisions: only newer pending ones notify, oldest first; the cursor never goes back.
        List<int[]> polled = Arrays.asList(new int[]{14, 1}, new int[]{12, 1}, new int[]{13, 0}, new int[]{9, 1});
        check(CardBoard.fresh(polled, 10).equals(Arrays.asList(1, 0)), "New pending decisions oldest first");
        check(CardBoard.fresh(polled, 14).isEmpty(), "Nothing new");
        check(CardBoard.noticeTitle("done", "News now").equals("Done: News now"), "A finished card says so");
        check(CardBoard.noticeTitle("failed", " ").equals("Failed: A card"), "A failed card without a title");
        check(CardBoard.noticeTitle("new", "2 new cards from your rules").equals("2 new cards from your rules"), "New cards keep their words");
        check(CardBoard.lastSeq(polled, 10) == 14 && CardBoard.lastSeq(polled, 20) == 20, "Last seq only grows");
        check(!CardBoard.answerFromNotification(true, true, true), "Locked approve that needs unlock opens the app");
        check(CardBoard.answerFromNotification(false, true, true), "Deny never needs the unlock");
        check(CardBoard.answerFromNotification(true, true, false) && CardBoard.answerFromNotification(true, false, true), "Other approves answer");
        int id = CardBoard.notificationId("9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d");
        check(id >= 1000 && id == CardBoard.notificationId("9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"), "Stable notification ids");

        // Phrases.
        phrase("Add a card: check the build cache settings", "Check the build cache settings", false, false);
        phrase("add a card for an agent to check the build cache settings", "Check the build cache settings", true, false);
        phrase("Chintu, create a task to review the release notes for the agent.", "Review the release notes", true, false);
        phrase("create a task: renew the domain", "Renew the domain", false, false);
        phrase("Create an agent task to summarise yesterday's failures", "Summarise yesterday's failures", true, false);
        phrase("add a card, assign it to an agent, tidy the docs folder", "Tidy the docs folder", true, false);
        phrase("Remind me to call home at 6:30.", "Call home at 6:30", false, true);
        phrase("remind me to ask an agent about it for an agent", "Ask an agent about it for an agent", false, true);
        phrase("Chintu remind me about the dentist on Friday", "The dentist on Friday", false, true);
        phrase("Add an agent card: rotate the staging keys", "Rotate the staging keys", true, false);
        phrase("add card send the report to the agency", "Send the report to the agency", false, false);
        for (String other : Arrays.asList("remind me", "remind me later", "add a card", "create a task for an agent",
                "what's on my calendar", "can you add a card to the board?", "please list my cards", "Additional cards are fine",
                "add a cardigan to my list", "create a task list for the sprint in Jira", "create a task queue in the worker")) {
            check(CardPhrase.parse(other) == null, "Not a card phrase: " + other);
        }
        check(CardPhrase.parse("add a card for an agent to check X").readBack()
                .equals("Add a card: Check X, label task, for an agent?"), "Read back for an agent");
        check(CardPhrase.parse("remind me to water the plants").readBack()
                .equals("Add a card: Water the plants, label task, for you?"), "Read back for you");

        check(CardPhrase.answer("Yes.") == CardPhrase.Answer.YES, "Yes");
        check(CardPhrase.answer("Chintu, yes please") == CardPhrase.Answer.YES, "Yes please");
        check(CardPhrase.answer("go ahead please") == CardPhrase.Answer.YES, "Go ahead please");
        check(CardPhrase.answer("No, cancel") == CardPhrase.Answer.OTHER, "Two answers in one are not a plain no");
        check(CardPhrase.answer("nope") == CardPhrase.Answer.NO && CardPhrase.answer("Don't.") == CardPhrase.Answer.NO, "No");
        check(CardPhrase.answer("yes and also check the logs") == CardPhrase.Answer.OTHER, "Longer replies are not answers");
        System.out.println("CardBoardTest passed " + assertions + " assertions");
    }
}
