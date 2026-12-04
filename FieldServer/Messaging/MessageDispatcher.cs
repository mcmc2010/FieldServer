using FieldServer.Connections;

namespace FieldServer.Messaging;

/// <summary>按消息 type 路由到对应 <see cref="IMessageHandler"/>。</summary>
public sealed class MessageDispatcher
{
    /// <summary>观察者（监控通道）允许发送的消息类型：只读 + 延迟测量。</summary>
    private static readonly HashSet<string> ObserverAllowedTypes = new(StringComparer.OrdinalIgnoreCase)
    {
        MessageTypes.WatchAll,
        MessageTypes.Ping
    };

    private readonly IReadOnlyDictionary<string, IMessageHandler> _handlers;

    public MessageDispatcher(IEnumerable<IMessageHandler> handlers)
    {
        _handlers = handlers.ToDictionary(h => h.MessageType, StringComparer.OrdinalIgnoreCase);
    }

    public async Task DispatchAsync(MessageContext context, IncomingMessage message)
    {
        // 观察者只收不发：拒绝 join/move/chat/battle_* 等业务消息，防止监控端影响游戏状态
        if (context.Connection.IsObserver && !ObserverAllowedTypes.Contains(message.Type))
        {
            await context.Connection.SendAsync(
                OutgoingMessage.Error($"观察者通道只读，不能发送 {message.Type}"));
            return;
        }

        if (_handlers.TryGetValue(message.Type, out var handler))
        {
            await handler.HandleAsync(context, message.Data);
            return;
        }
        await context.Connection.SendAsync(OutgoingMessage.Error($"未知消息类型: {message.Type}"));
    }
}
