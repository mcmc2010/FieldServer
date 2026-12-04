using FieldServer.Messaging;

namespace FieldServer.Connections;

/// <summary>
/// 单个客户端连接的抽象。发送经独立队列异步执行，
/// 保证广播不会被慢消费者阻塞。
/// </summary>
public interface IClientConnection
{
    string Id { get; }

    /// <summary>当前所在房间，未加入为 null。</summary>
    int? CurrentRoomId { get; set; }

    /// <summary>是否为观察者（dashboard 监控通道）：只读、只收不发业务消息。</summary>
    bool IsObserver { get; }

    /// <summary>
    /// 切换为观察者发送策略：更大队列 + 队列满时丢最旧帧（监控端丢帧可接受，
    /// 不能因为事件洪峰把监控连接当慢消费者踢掉）。幂等。
    /// </summary>
    void EnableObserverMode();

    /// <summary>序列化后入队发送。</summary>
    ValueTask SendAsync(OutgoingMessage message);

    /// <summary>已序列化载荷直接入队（房间广播用，整房间只序列化一次）。</summary>
    bool EnqueueRaw(byte[] payload);

    Task CloseAsync(string reason);
}
