package ai.chintu.core;

import java.util.ArrayList;
import java.util.Collections;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * The phone's view of the gateway's board (contract schemas Card, CardsPage, Decision): which column a card is shown
 * in, in what order, with what count, and the small rules the card forms need. Plain Java so it is tested off-device.
 */
public final class CardBoard {
    /** The board's sections in the order the phone shows them. claimed and running share one section. */
    public enum Column {
        WAITING("Waiting on you"), REVIEW("Review"), RUNNING("Running"), BACKLOG("Backlog"), DONE_TODAY("Done today"),
        FAILED("Failed");

        public final String title;

        Column(String title) { this.title = title; }
    }

    /** One card as listed by GET /api/v1/cards; {@code updatedDay} is updated_at as a local yyyy-MM-dd. */
    public static final class Entry {
        private final String id;
        private final String title;
        private final String label;
        private final String status;
        private final String sourceKind;
        private final boolean assignToAgent;
        private final String updatedDay;

        public Entry(String id, String title, String label, String status, String sourceKind, boolean assignToAgent,
                     String updatedDay) {
            this.id = id;
            this.title = title;
            this.label = label;
            this.status = status;
            this.sourceKind = sourceKind;
            this.assignToAgent = assignToAgent;
            this.updatedDay = updatedDay;
        }

        public String id() { return id; }
        public String title() { return title; }
        public String label() { return label; }
        public String status() { return status; }
        public String sourceKind() { return sourceKind; }
        public boolean assignToAgent() { return assignToAgent; }
        public String updatedDay() { return updatedDay; }
    }

    public static final class Group {
        private final Column column;
        private final List<Entry> cards;
        private final int count;

        Group(Column column, List<Entry> cards, int count) {
            this.column = column;
            this.cards = Collections.unmodifiableList(cards);
            this.count = count;
        }

        public Column column() { return column; }
        public List<Entry> cards() { return cards; }
        /** Cards in this column across the whole board (CardsPage.counts), or the rows shown for Done today. */
        public int count() { return count; }
    }

    private static final Pattern DAY = Pattern.compile("^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$");

    private CardBoard() {}

    /** The section a status belongs to; null for a status this phone does not know (a newer gateway). */
    public static Column column(String status) {
        if (status == null) return null;
        switch (status) {
            case "waiting": return Column.WAITING;
            case "review": return Column.REVIEW;
            case "claimed": case "running": return Column.RUNNING;
            case "backlog": return Column.BACKLOG;
            case "done": return Column.DONE_TODAY;
            case "failed": return Column.FAILED;
            default: return null;
        }
    }

    /**
     * Every section, in display order, with its cards in the order the gateway listed them (newest change first).
     * Done shows only cards finished today; counts come from CardsPage.counts where the gateway gives them.
     */
    public static List<Group> group(List<Entry> cards, Map<String, Integer> counts, String today) {
        Map<Column, List<Entry>> byColumn = new EnumMap<>(Column.class);
        for (Column c : Column.values()) byColumn.put(c, new ArrayList<>());
        for (Entry card : cards) {
            Column c = column(card.status());
            if (c == null) continue;
            if (c == Column.DONE_TODAY && (today == null || !today.equals(card.updatedDay()))) continue;
            byColumn.get(c).add(card);
        }
        List<Group> groups = new ArrayList<>();
        for (Column c : Column.values()) {
            List<Entry> rows = byColumn.get(c);
            int count;
            switch (c) {
                case DONE_TODAY: count = rows.size(); break;
                case RUNNING: count = Math.max(rows.size(), count(counts, "claimed") + count(counts, "running")); break;
                default: count = Math.max(rows.size(), count(counts, c.name().toLowerCase(java.util.Locale.ROOT)));
            }
            groups.add(new Group(c, rows, count));
        }
        return groups;
    }

    private static int count(Map<String, Integer> counts, String key) {
        Integer value = counts == null ? null : counts.get(key);
        return value == null ? 0 : value;
    }

    /** How a card's source reads on a row. */
    public static String sourceName(String kind) {
        if (kind == null) return "";
        switch (kind) {
            case "owner": return "added by you";
            case "template": return "recurring";
            case "trigger": return "trigger";
            case "agent": return "from an agent";
            case "conversation": return "from a chat";
            default: return kind;
        }
    }

    /** A list field typed as text: comma or newline separated, trimmed, empty and repeated values dropped. */
    public static List<String> splitList(String typed) {
        List<String> values = new ArrayList<>();
        if (typed == null) return values;
        for (String part : typed.split("[,\\n]")) {
            String value = part.trim();
            if (!value.isEmpty() && !values.contains(value)) values.add(value);
        }
        return values;
    }

    /** A due date or date field: empty (none) or a real yyyy-MM-dd. */
    public static boolean validDay(String value) {
        if (value == null || value.isEmpty()) return true;
        if (!DAY.matcher(value).matches()) return false;
        try {
            java.time.LocalDate.parse(value);
            return true;
        } catch (java.time.DateTimeException e) {
            return false;
        }
    }

    /** Whether an agent may be ticked for a label's assignee (person labels are the owner's own). */
    public static boolean canAssign(String assignee) { return !"person".equals(assignee); }

    /** The tick a new card starts with: agent labels ticked, the rest unticked. */
    public static boolean assignByDefault(String assignee) { return "agent".equals(assignee); }

    /** Decisions newer than the last one seen, pending only, oldest first. Plain values: seq and state per decision. */
    public static List<Integer> fresh(List<int[]> seqAndPending, long lastSeen) {
        List<Integer> out = new ArrayList<>();
        for (int i = 0; i < seqAndPending.size(); i++) {
            int[] value = seqAndPending.get(i);
            if (value[0] > lastSeen && value[1] != 0) out.add(i);
        }
        out.sort((a, b) -> Integer.compare(seqAndPending.get(a)[0], seqAndPending.get(b)[0]));
        return out;
    }

    /** The highest seq after a poll; never goes back. */
    public static long lastSeq(List<int[]> seqAndPending, long lastSeen) {
        long last = lastSeen;
        for (int[] value : seqAndPending) last = Math.max(last, value[0]);
        return last;
    }

    /**
     * Whether a notification action may answer at once. An approve that needs an unlocked phone, while the phone is
     * locked, must open the app instead; deny never needs the unlock.
     */
    public static boolean answerFromNotification(boolean approve, boolean needsUnlock, boolean locked) {
        return !(approve && needsUnlock && locked);
    }

    /** The title of a notification about a card that needs no answer: it finished, failed, or is new. */
    public static String noticeTitle(String kind, String title) {
        String name = title == null || title.trim().isEmpty() ? "A card" : title.trim();
        if ("done".equals(kind)) return "Done: " + name;
        if ("failed".equals(kind)) return "Failed: " + name;
        return name;
    }

    /** A stable notification id per decision, away from the app's fixed ids (41, 42 and so on). */
    public static int notificationId(String decisionId) {
        return 1000 + (decisionId == null ? 0 : (decisionId.hashCode() & 0x3fffffff) % 1_000_000);
    }
}
