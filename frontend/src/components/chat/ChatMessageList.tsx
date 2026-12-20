import React from 'react';
import type { ChatMessage as ChatMessageType, SourceEvidence } from '../../types/chat';
import { ChatMessage } from './ChatMessage';

interface ChatMessageListProps {
  messages: ChatMessageType[];
  onToggleThinking: (id: string) => void;
  onExplore: (evidence: SourceEvidence) => void;
}

export const ChatMessageList: React.FC<ChatMessageListProps> = ({ messages, onToggleThinking, onExplore }) => (
  <>
    {messages.map((message) => {
      const isEmptyAssistant =
        message.role === 'assistant' &&
        message.content.trim().length === 0 &&
        !message.thinking;

      return isEmptyAssistant ? null : (
        <ChatMessage key={message.id} message={message} onToggleThinking={onToggleThinking} onExplore={onExplore} />
      );
    })}
  </>
);
