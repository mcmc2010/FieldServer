using System.Collections.Concurrent;

namespace FieldServer.Connections;

/// <summary>
/// 全局观察者：订阅房间广播事件的特殊连接（dashboard 监控端）。
/// 观察者在房间/对战广播出口处收到同样的载荷，只读、不影响游戏逻辑。
/// </summary>
public interface IGlobalObserver
{
    int WatcherCount { get; }

    /// <summary>
    /// 注册（或更新）观察者订阅：<paramref name="roomId"/> 为 null 表示全服事件，
    /// 指定房间号则只接收该房间的事件（服务端过滤，避免监控端解析全服流量）。
    /// </summary>
    void Add(IClientConnection connection, int? roomId = null);

    void Remove(string connectionId);

    /// <summary>把房间/对战广播的已序列化载荷投递给订阅了该房间的观察者。</summary>
    void Fanout(int roomId, byte[] payload);
}

/// <summary>观察者注册表。发送均为 Channel 入队（非阻塞），与成员广播同一约定。</summary>
public sealed class GlobalObserver : IGlobalObserver
{
    private sealed record Watcher(IClientConnection Connection, int? RoomId);

    private readonly ConcurrentDictionary<string, Watcher> _watchers = new();

    public int WatcherCount => _watchers.Count;

    public void Add(IClientConnection connection, int? roomId = null) =>
        _watchers[connection.Id] = new Watcher(connection, roomId);

    public void Remove(string connectionId) => _watchers.TryRemove(connectionId, out _);

    public void Fanout(int roomId, byte[] payload)
    {
        foreach (var (_, watcher) in _watchers)
        {
            if (watcher.RoomId is int subscribed && subscribed != roomId) continue;
            watcher.Connection.EnqueueRaw(payload);
        }
    }
}
