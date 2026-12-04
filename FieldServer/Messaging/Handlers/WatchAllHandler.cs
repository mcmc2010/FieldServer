using System.Text.Json;
using FieldServer.Connections;
using FieldServer.Rooms;

namespace FieldServer.Messaging.Handlers;

/// <summary>
/// 处理 watch_all：把当前连接注册为观察者，接收房间/对战广播（dashboard 用）。
/// data 可选 <c>{ roomId }</c>：省略 = 订阅全服事件；指定 = 只收该房间事件（服务端过滤）。
/// 观察者为只读通道：注册后除 watch_all / ping 外的业务消息一律拒绝（见 MessageDispatcher）。
/// </summary>
public sealed class WatchAllHandler : IMessageHandler
{
    private readonly IGlobalObserver _observer;
    private readonly IRoomManager _rooms;

    public WatchAllHandler(IGlobalObserver observer, IRoomManager rooms)
    {
        _observer = observer;
        _rooms = rooms;
    }

    public string MessageType => MessageTypes.WatchAll;

    public async Task HandleAsync(MessageContext context, JsonElement data)
    {
        int? roomId = null;
        if (data.ValueKind == JsonValueKind.Object && data.TryGetProperty("roomId", out var roomEl))
        {
            if (roomEl.ValueKind != JsonValueKind.Number || !roomEl.TryGetInt32(out var parsed) || parsed < 0)
            {
                await context.Connection.SendAsync(
                    OutgoingMessage.Error("watch_all 参数无效，期望 { roomId?: number }"));
                return;
            }
            roomId = parsed;
        }

        // 观察者不入房：已入房的连接注册观察者会同时收到成员广播与观察者 Fanout（重复投递）
        if (context.Connection.CurrentRoomId is not null)
        {
            await context.Connection.SendAsync(
                OutgoingMessage.Error("观察者不能加入房间，请先 leave 再 watch_all"));
            return;
        }

        context.Connection.EnableObserverMode(); // 观察者发送策略：更大队列 + 丢帧不断连
        _observer.Add(context.Connection, roomId);

        await context.Connection.SendAsync(OutgoingMessage.Of(MessageTypes.Watching,
            new WatchingPayload(_rooms.RoomCount, _observer.WatcherCount, roomId)));
    }
}
