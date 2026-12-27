#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
TEST_DIR=$(mktemp -d)
trap 'rm -rf "$TEST_DIR"' EXIT HUP INT TERM
JAVAC=${JAVA_HOME:+$JAVA_HOME/bin/}javac
JAVA=${JAVA_HOME:+$JAVA_HOME/bin/}java
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/*.java tests/CoreTest.java
"$JAVA" -cp "$TEST_DIR" CoreTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/ChatTranscript.java tests/ChatTranscriptTest.java
"$JAVA" -cp "$TEST_DIR" ChatTranscriptTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/SseParser.java tests/SseParserTest.java
"$JAVA" -cp "$TEST_DIR" SseParserTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/AtariaBoard.java tests/AtariaBoardTest.java
"$JAVA" -cp "$TEST_DIR" AtariaBoardTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/ConversationPolicy.java app/src/main/java/ai/chintu/core/ResumeAnswer.java app/src/main/java/ai/chintu/core/AppAction.java app/src/main/java/ai/chintu/core/VoiceCommand.java app/src/main/java/ai/chintu/core/ChatLabels.java tests/ConversationTest.java
"$JAVA" -cp "$TEST_DIR" ConversationTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/CardBoard.java app/src/main/java/ai/chintu/core/CardPhrase.java app/src/main/java/ai/chintu/core/AppAction.java app/src/main/java/ai/chintu/core/VoiceCommand.java tests/CardBoardTest.java
"$JAVA" -cp "$TEST_DIR" CardBoardTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/AppAction.java app/src/main/java/ai/chintu/core/VoiceCommand.java tests/AppActionTest.java
"$JAVA" -cp "$TEST_DIR" AppActionTest
"$JAVAC" -d "$TEST_DIR" app/src/main/java/ai/chintu/core/LiveOutbox.java tests/LiveOutboxTest.java
"$JAVA" -cp "$TEST_DIR" LiveOutboxTest
