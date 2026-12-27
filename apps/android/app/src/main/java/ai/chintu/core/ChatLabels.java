package ai.chintu.core;

import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** How chats, models, permissions and gateway versions are named and compared on the phone. Pure and locale-safe. */
public final class ChatLabels {
    private static final Pattern MODEL = Pattern.compile("^claude-([a-z]+)-(\\d+)-(\\d+)$");
    private static final Pattern VERSION = Pattern.compile("^(\\d+)\\.(\\d+)\\.(\\d+)");

    private ChatLabels() {}

    /** A tag as the gateway stores it: lowercase, words joined by hyphens, at most 32 characters; "" when nothing is left. */
    public static String tagName(String value) {
        if (value == null) return "";
        String tag = value.trim().toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]+", "-").replaceAll("^-+|-+$", "");
        if (tag.length() > 32) tag = tag.substring(0, 32).replaceAll("-+$", "");
        return tag;
    }

    /** "claude-sonnet-5-5" reads as "Sonnet 5.5"; other names are shown as they are. */
    public static String modelName(String model) {
        if (model == null) return "";
        Matcher match = MODEL.matcher(model);
        if (!match.matches()) return model;
        String family = match.group(1);
        return Character.toUpperCase(family.charAt(0)) + family.substring(1) + " " + match.group(2) + "." + match.group(3);
    }

    /** The first offered model of a spoken family ("opus", "sonnet", "haiku"), or null. */
    public static String modelForFamily(List<String> models, String family) {
        if (models == null || family == null || family.isEmpty()) return null;
        for (String model : models) {
            if (("-" + model + "-").contains("-" + family + "-")) return model;
        }
        return null;
    }

    public static String profileName(String profile) {
        if (profile == null) return "";
        switch (profile) {
            case "inspect": return "Read-only";
            case "develop": return "Read and write";
            case "desktop": return "Full access";
            case "screen": return "Screen control";
            default: return profile;
        }
    }

    /** True when the gateway's api_version is at least {@code minimum}; an unknown or malformed version is older. */
    public static boolean apiAtLeast(String version, String minimum) {
        int[] have = parse(version), need = parse(minimum);
        if (have == null || need == null) return false;
        for (int i = 0; i < 3; i++) {
            if (have[i] != need[i]) return have[i] > need[i];
        }
        return true;
    }

    private static int[] parse(String version) {
        if (version == null) return null;
        Matcher match = VERSION.matcher(version);
        if (!match.find()) return null;
        try {
            return new int[]{Integer.parseInt(match.group(1)), Integer.parseInt(match.group(2)), Integer.parseInt(match.group(3))};
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
