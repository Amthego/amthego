// SPDX-License-Identifier: Apache-2.0
package amthe.integration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

import amthe.Agent;
import amthe.Guard;
import amthe.ToolGuard;
import dev.langchain4j.agent.tool.ToolExecutionRequest;
import dev.langchain4j.agent.tool.ToolSpecification;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.ToolExecutionResultMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.service.AiServices;
import dev.langchain4j.service.tool.ToolExecutor;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.ai.chat.messages.AssistantMessage;
import org.springframework.ai.chat.messages.Message;
import org.springframework.ai.chat.messages.ToolResponseMessage;
import org.springframework.ai.chat.messages.UserMessage;
import org.springframework.ai.chat.model.Generation;
import org.springframework.ai.chat.prompt.Prompt;
import org.springframework.ai.model.tool.DefaultToolCallingManager;
import org.springframework.ai.model.tool.ToolCallingChatOptions;
import org.springframework.ai.tool.ToolCallback;
import org.springframework.ai.tool.definition.ToolDefinition;

/**
 * The Amthego tool guard inside REAL LangChain4j (AiServices, with a scripted chat model) and Spring
 * AI (DefaultToolCallingManager) (2026-12-22). Allowed: the tool runs once, with the arguments the
 * token binds. Over the cap: the tool does not run and the model gets the refusal as the tool's
 * result. Needs target/debug/amthe_parser (skipped otherwise).
 */
class FrameworksTest {
    static final Path BINARY = Path.of("..", "..", "..", "target", "debug", "amthe_parser").toAbsolutePath().normalize();
    static Process server;
    static ToolGuard gate;

    static int freePort() throws Exception {
        try (ServerSocket s = new ServerSocket(0)) {
            return s.getLocalPort();
        }
    }

    @BeforeAll
    static void start() throws Exception {
        if (!Files.exists(BINARY)) return;
        Path dir = Files.createTempDirectory("amthe_frameworks_");
        int port = freePort();
        ProcessBuilder pb = new ProcessBuilder(BINARY.toString()).directory(dir.toFile()).redirectErrorStream(true)
            .redirectOutput(dir.resolve("server.log").toFile());
        Map<String, String> env = pb.environment();
        env.keySet().removeIf(k -> k.startsWith("AMTHE_"));
        env.putAll(Map.of("AMTHE_PORT", String.valueOf(port), "AMTHE_REST_PORT", String.valueOf(freePort()), "AMTHE_KB_VERIFY", "off",
            "AMTHE_POLICY_AUTHORS", "owner_*", "AMTHE_ACTION_DEFAULT", "deny"));
        server = pb.start();
        for (int i = 0; i < 240; i++) {
            try (Socket s = new Socket("127.0.0.1", port)) {
                if (Files.exists(dir.resolve("amthe_adn.db.server_key.pub"))) break;
            } catch (Exception e) {
                // not yet
            }
            Thread.sleep(250);
        }
        Agent owner = new Agent("owner_fw", dir.resolve("keys/owner.key")), bot = new Agent("bot_fw", dir.resolve("keys/bot.key"));
        owner.port = port;
        bot.port = port;
        assertTrue(owner.register());
        assertTrue(bot.register());
        owner.sendRelations(List.of(Map.of("type", "PERFORM", "subject", "bot_fw", "object", "refund_order", "modality", "MAY",
            "amount_at_most", "100")));
        gate = new ToolGuard(bot, new Guard(Files.readString(dir.resolve("amthe_adn.db.server_key.pub")).strip()));
    }

    @AfterAll
    static void stop() {
        if (server != null) server.destroy();
    }

    interface Assistant {
        String chat(String message);
    }

    /** A chat model that asks for the tool once, then answers with what the tool returned. */
    static ChatModel scripted(String arguments) {
        return new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest request) {
                List<ChatMessage> msgs = request.messages();
                ChatMessage last = msgs.get(msgs.size() - 1);
                if (last instanceof ToolExecutionResultMessage r) {
                    return ChatResponse.builder().aiMessage(AiMessage.from("tool said: " + r.text())).build();
                }
                return ChatResponse.builder().aiMessage(AiMessage.from(ToolExecutionRequest.builder().id("c1")
                    .name("refund_order").arguments(arguments).build())).build();
            }
        };
    }

    @Test
    void langchain4jAiServiceRunsTheGuardedToolOnlyWhenAllowed() throws Exception {
        assumeTrue(gate != null, "cargo build --bin amthe_parser requis");
        List<String> ran = new ArrayList<>();
        ToolGuard.Tool refund = gate.guard("refund_order", "amount", json -> {
            ran.add(json);
            return "refunded";
        });
        ToolSpecification spec = ToolSpecification.builder().name("refund_order").description("Refund an order.").build();
        ToolExecutor executor = (request, memoryId) -> {
            try {
                return refund.call(request.arguments());
            } catch (Exception e) {
                throw new IllegalStateException(e);
            }
        };
        Assistant ok = AiServices.builder(Assistant.class).chatModel(scripted("{\"order_id\":42,\"amount\":80}"))
            .tools(Map.of(spec, executor)).build();
        assertEquals("tool said: refunded", ok.chat("refund order 42"));
        assertEquals(List.of("{\"amount\":80,\"order_id\":42}"), ran);
        Assistant over = AiServices.builder(Assistant.class).chatModel(scripted("{\"order_id\":42,\"amount\":500}"))
            .tools(Map.of(spec, executor)).build();
        String answer = over.chat("refund order 42");
        assertTrue(answer.startsWith("tool said: Refused by Amthego: action \"refund_order\", reason conditions_not_met"), answer);
        assertEquals(1, ran.size());
    }

    static String springCall(ToolCallback cb, String arguments) {
        Prompt prompt = new Prompt(List.of(new UserMessage("refund order 42")),
            ToolCallingChatOptions.builder().toolCallbacks(List.of(cb)).build());
        AssistantMessage asks = AssistantMessage.builder().content("")
            .toolCalls(List.of(new AssistantMessage.ToolCall("c1", "function", "refund_order", arguments))).build();
        var result = DefaultToolCallingManager.builder().build()
            .executeToolCalls(prompt, new org.springframework.ai.chat.model.ChatResponse(List.of(new Generation(asks))));
        List<Message> history = result.conversationHistory();
        return ((ToolResponseMessage) history.get(history.size() - 1)).getResponses().get(0).responseData();
    }

    @Test
    void springAiToolCallingManagerRunsTheGuardedToolOnlyWhenAllowed() {
        assumeTrue(gate != null, "cargo build --bin amthe_parser requis");
        List<String> ran = new ArrayList<>();
        ToolGuard.Tool refund = gate.guard("refund_order", "amount", json -> {
            ran.add(json);
            return "refunded";
        });
        ToolCallback cb = new ToolCallback() {
            @Override
            public ToolDefinition getToolDefinition() {
                return ToolDefinition.builder().name("refund_order").description("Refund an order.")
                    .inputSchema("{\"type\":\"object\"}").build();
            }

            @Override
            public String call(String input) {
                try {
                    return refund.call(input);
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }
        };
        assertEquals("refunded", springCall(cb, "{\"order_id\":42,\"amount\":80}"));
        assertEquals(List.of("{\"amount\":80,\"order_id\":42}"), ran);
        String refused = springCall(cb, "{\"order_id\":42,\"amount\":500}");
        assertTrue(refused.startsWith("Refused by Amthego: action \"refund_order\", reason conditions_not_met"), refused);
        assertEquals(1, ran.size());
    }
}
