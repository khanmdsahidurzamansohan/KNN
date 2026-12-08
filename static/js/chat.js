(() => {
    // =====================================
    // HTML ELEMENTS
    // =====================================

    const messagesBox = document.getElementById("messages");
    const statusBox = document.getElementById("status");
    const messageForm = document.getElementById("messageForm");
    const messageInput = document.getElementById("messageInput");
    const sourceLanguage = document.getElementById("sourceLanguage");
    const sendButton = document.getElementById("sendButton");
    const chatTitle = document.getElementById("chatTitle");
    const chatWelcome = document.getElementById("chatWelcome");
    const chatContactAvatar = document.getElementById("chatContactAvatar");

    // =====================================
    // CHAT CONFIGURATION
    // =====================================

    const config = window.KNN_CHAT || {};

    const params = new URLSearchParams(window.location.search);
    const conversationParam = params.get("conversation");

    const conversationId =
        conversationParam && /^\d+$/.test(conversationParam)
            ? Number(conversationParam)
            : null;

    const currentUserId = Number(
        config.currentUserId ??
        document.body.dataset.userId ??
        -1
    );

    let joined = false;
    let loaded = false;
    let sending = false;

    const shownIds = new Set();
    const queuedMessages = [];

    // =====================================
    // STATUS FUNCTIONS
    // =====================================

    function setStatus(message) {
        if (statusBox) {
            statusBox.textContent = message;
        }
    }

    function setSendEnabled(enabled) {
        if (sendButton) {
            sendButton.disabled = !enabled;
        }

        if (messageInput) {
            messageInput.disabled = !enabled;
        }

        if (sourceLanguage) {
            sourceLanguage.disabled = !enabled;
        }
    }
    function setSending(value) {
        sending = value;

        if (sendButton) {
            sendButton.disabled = !joined || value;
        }

        if (messageInput) {
            messageInput.disabled = !joined || value;
        }

        if (sourceLanguage) {
            sourceLanguage.disabled = !joined || value;
        }
    }

    // =====================================
    // ADD MESSAGE TO CHAT
    // =====================================

    function addMessage(message) {
        if (!messagesBox || !message) return;

        // Update existing message if already displayed
        if (
            message.id !== undefined &&
            message.id !== null &&
            shownIds.has(message.id)
        ) {
            const existingMessage = messagesBox.querySelector(
                `[data-message-id="${message.id}"]`
            );

            if (existingMessage) {
                const translated = existingMessage.querySelector(
                    ".translation div"
                );

                if (translated) {
                    translated.textContent =
                        message.translated_text ||
                        (message.translation_status === "failed"
                            ? "Translation failed. The original message was saved."
                            : "Translation is processing...");
                }
            }

            return;
        }

        if (message.id !== undefined && message.id !== null) {
            shownIds.add(message.id);
        }

        const item = document.createElement("div");
        item.dataset.messageId = message.id;

        if (message.id !== undefined && message.id !== null) {
            item.dataset.messageId = String(message.id);
        }

        const mine =
            Number(message.sender_id) === currentUserId;

        item.className = "message" + (mine ? " mine" : "");

        // Sender information
        const meta = document.createElement("div");
        meta.className = "meta";

        meta.textContent =
            `${message.sender_name || "User"} · ${message.created_at || ""}`;

        item.appendChild(meta);

        // Original message
        const originalLabel = document.createElement("strong");
        originalLabel.textContent = "Original message";

        item.appendChild(originalLabel);

        const original = document.createElement("div");
        original.textContent = message.original_text || "";

        item.appendChild(original);

        // Translation
        const translation = document.createElement("div");
        translation.className = "translation";

        const translationLabel = document.createElement("strong");
        translationLabel.textContent = "Translation";

        translation.appendChild(translationLabel);

        const translated = document.createElement("div");

        if (message.translated_text) {
            translated.textContent = message.translated_text;
        } else if (message.translation_status === "failed") {
            translated.textContent =
                "Translation failed. The original message was saved.";
        } else {
            translated.textContent = "No translation available.";
        }

        translation.appendChild(translated);
        item.appendChild(translation);

        messagesBox.appendChild(item);

        messagesBox.scrollTop = messagesBox.scrollHeight;

        if (chatWelcome) {
            chatWelcome.style.display = "none";
        }
    }

    // =====================================
    // LOAD OLD MESSAGES
    // =====================================

    async function loadMessages() {
        if (!messagesBox || !conversationId) {
            return;
        }

        const url = config.messagesUrlTemplate
            ? config.messagesUrlTemplate.replace(
                "999999",
                String(conversationId)
            )
            : `/api/chat/${conversationId}/messages`;

        try {
            const response = await fetch(url);
            const data = await response.json();

            if (!response.ok) {
                throw new Error(
                    data.error || "Could not load messages."
                );
            }

            if (!Array.isArray(data.messages)) {
                throw new Error("Invalid messages response from server.");
            }

            messagesBox.replaceChildren();
            shownIds.clear();

            // Load previous messages
            data.messages.forEach(addMessage);

            loaded = true;

            // Show messages received while old messages were loading
            queuedMessages.forEach(addMessage);
            queuedMessages.length = 0;

            if (chatWelcome) {
                chatWelcome.style.display =
                    messagesBox.children.length === 0 ? "flex" : "none";
            }

            setStatus(
                "Conversation loaded. You can send messages now."
            );
        } catch (error) {
            console.error("Load Messages Error:", error);
            setStatus(error.message);
        }
    }

    // =====================================
    // SOCKET.IO CONNECTION
    // =====================================

    if (typeof window.io !== "function") {
        setStatus("Socket.IO could not load. Please refresh the page.");
        setSendEnabled(false);
        return;
    }

    window.socket = window.io();
    const socket = window.socket;

    // =====================================
    // SEND MESSAGE
    // =====================================

    if (messageForm) {
        messageForm.addEventListener("submit", (event) => {
            event.preventDefault();

            const text = messageInput
                ? messageInput.value.trim()
                : "";

            if (!conversationId || !Number.isFinite(conversationId)) {
                setStatus("Please select a conversation first.");
                return;
            }

            if (!text) {
                setStatus("Type a message first.");
                return;
            }

            if (text.length > 2000) {
                setStatus("Messages must be 2,000 characters or fewer.");
                return;
            }

            if (!joined || !socket.connected) {
                setStatus("Please wait. Connecting to chat...");
                return;
            }

            if (sending) {
                return;
            }

            const selectedLanguage = sourceLanguage
                ? sourceLanguage.value
                : "en";

            // Send message to Flask backend
            socket.emit("send_chat_message", {
                conversation_id: conversationId,
                text: text,
                source_language: selectedLanguage
            });

            setSending(true);
            setStatus("Sending message...");
        });
    }

    // =====================================
    // SOCKET CONNECT
    // =====================================

    socket.on("connect", () => {
        console.log(
            "Socket connected! Joining conversation:",
            conversationId
        );

        if (!conversationId || !Number.isFinite(conversationId)) {
            setStatus(
                "Connected. Select a conversation or start one."
            );
            return;
        }

        joined = false;
        setSendEnabled(false);
        setStatus("Connecting to chat...");

        socket.emit("join_chat", {
            conversation_id: conversationId
        });
    });

    // =====================================
    // JOINED CHAT
    // =====================================

    socket.on("joined_chat", (data) => {
        console.log("Successfully joined chat room:", data);

        if (
            Number(data.conversation_id) !== conversationId
        ) {
            return;
        }

        joined = true;
        setSendEnabled(true);
        setStatus("Connected. Loading messages...");

        if (!loaded) {
            loadMessages();
        }
    });

    // =====================================
    // RECEIVE NEW MESSAGE
    // =====================================

    socket.on("new_chat_message", (message) => {
        console.log(
            "New message received via socket:",
            message
        );

        if (
            Number(message.conversation_id) !== conversationId
        ) {
            return;
        }

        // If old messages are loading, queue this message
        if (!loaded) {
            queuedMessages.push(message);
        } else {
            addMessage(message);
        }

        // Check whether this is our own message
        const mine =
            Number(message.sender_id) === currentUserId;

        if (mine) {
            if (
                messageInput &&
                message.original_text === messageInput.value.trim()
            ) {
                messageInput.value = "";
            }

            setSending(false);

            if (messageInput) {
                messageInput.focus();
            }
        }

        setStatus(
            message.translation_status === "failed"
                ? "Message delivered, but translation failed."
                : "Message delivered."
        );
    });

    // =====================================
    // CHAT ERROR
    // =====================================

    socket.on("chat_error", (data) => {
        console.error(
            "CHAT ERROR DETAILS:",
            JSON.stringify(data, null, 2)
        );

        setSending(false);

        setStatus(
            data?.error || "A chat error occurred."
        );
    });

    // =====================================
    // SOCKET DISCONNECT
    // =====================================

    socket.on("disconnect", () => {
        console.log("Socket disconnected.");

        joined = false;
        setSending(false);
        setSendEnabled(false);
        setStatus("Disconnected. Reconnecting...");
    });

    // =====================================
    // SOCKET RECONNECT ERROR
    // =====================================

    socket.on("connect_error", (error) => {
        console.error("Socket Connection Error:", error);

        joined = false;
        setSending(false);
        setSendEnabled(false);
        setStatus("Connection failed. Please check your server.");
    });

    // =====================================
    // INITIAL CHAT PAGE SETUP
    // =====================================

    if (conversationId && Number.isFinite(conversationId)) {
        const activeLink = document.querySelector(
            `.friend[href*="conversation=${conversationId}"]`
        );

        if (activeLink && chatTitle) {
            activeLink.classList.add("active");

            const friendName =
                activeLink.querySelector(".friend-details strong");

            chatTitle.textContent = friendName
                ? "Chat with " + friendName.textContent.trim()
                : "Private conversation";

            if (chatContactAvatar) {
                chatContactAvatar.textContent = friendName
                    ? friendName.textContent.trim().charAt(0).toUpperCase()
                    : "K";
            }
        } else if (chatTitle) {
            chatTitle.textContent = "Private conversation";
        }

        setSendEnabled(false);
        setStatus("Connecting to chat...");
    } else {
        if (chatTitle) {
            chatTitle.textContent = "No conversation selected";
        }

        setSendEnabled(false);

        if (messageInput) {
            messageInput.placeholder =
                "Start a conversation first";
        }
    }
})();