using System.Net.WebSockets;
using System.Text.Json;
using System.Threading.Channels;
using FieldServer.Configuration;
using FieldServer.Messaging;

namespace FieldServer.Connections;

/// <summary>
/// 基于 WebSocket 的连接实现：
/// 独立发送循环（Channel 有界队列）保证同一时刻只有一个 SendAsync 写 socket；
/// 玩家连接：队列持续满说明是慢消费者，主动断开以保护服务器。
/// 观察者连接（<see cref="EnableObserverMode"/>）：更大队列 + 满时丢最旧帧，不断开。
/// </summary>
public sealed class WebSocketClientConnection : IClientConnection, IAsyncDisposable
{
    private static readonly JsonSerializerOptions JsonOptions = JsonSerializerOptions.Web;

    private readonly WebSocket _socket;
    private readonly Task _sendLoop;
    private readonly CancellationTokenSource _closed = new();
    private readonly ILogger _logger;
    private readonly int _observerQueueCapacity;

    private Channel<byte[]> _sendQueue;
    private volatile bool _observerMode;
    private volatile bool _closing;

    public string Id { get; } = Guid.NewGuid().ToString("N")[..8];
    public int? CurrentRoomId { get; set; }
    public bool IsObserver => _observerMode;

    public WebSocketClientConnection(WebSocket socket, FieldServerOptions options, ILogger logger)
    {
        _socket = socket;
        _logger = logger;
        _observerQueueCapacity = options.ObserverQueueCapacity > 0
            ? options.ObserverQueueCapacity
            : options.SendQueueCapacity;
        _sendQueue = CreateQueue(options.SendQueueCapacity, BoundedChannelFullMode.Wait);
        _sendLoop = Task.Run(SendLoopAsync);
    }

    private static Channel<byte[]> CreateQueue(int capacity, BoundedChannelFullMode fullMode) =>
        Channel.CreateBounded<byte[]>(new BoundedChannelOptions(capacity)
        {
            SingleReader = true,
            SingleWriter = false,
            FullMode = fullMode // 玩家：Wait（TryWrite 满则断开）；观察者：DropOldest（TryWrite 永不因满失败）
        });

    public void EnableObserverMode()
    {
        if (_observerMode) return; // 幂等：重复 watch_all 只更新订阅，不重建队列
        _observerMode = true;

        var old = Interlocked.Exchange(ref _sendQueue,
            CreateQueue(_observerQueueCapacity, BoundedChannelFullMode.DropOldest));

        // 搬运旧队列中尚未发送的帧；并发写入旧队列的帧可能丢失（监控通道允许丢帧）
        while (old.Reader.TryRead(out var payload)) _sendQueue.Writer.TryWrite(payload);
        old.Writer.TryComplete();
    }

    public ValueTask SendAsync(OutgoingMessage message)
    {
        EnqueueRaw(JsonSerializer.SerializeToUtf8Bytes(message, JsonOptions));
        return ValueTask.CompletedTask;
    }

    public bool EnqueueRaw(byte[] payload)
    {
        if (Volatile.Read(ref _sendQueue).Writer.TryWrite(payload)) return true;

        // 观察者：DropOldest 队列不会因满失败，走到这里只可能是通道已关闭 → 静默丢弃。
        // 正在关闭的连接同理，不再告警。
        if (_observerMode || _closing) return false;

        // 队列满（慢消费者）。连接可能正在被释放，Cancel 需容错。
        try
        {
            if (!_closed.IsCancellationRequested)
            {
                _logger.LogWarning("连接 {Id} 发送队列溢出（慢消费者），断开", Id);
                _closed.Cancel();
            }
        }
        catch (ObjectDisposedException) { /* 连接已释放 */ }
        return false;
    }

    private async Task SendLoopAsync()
    {
        try
        {
            while (!_closed.IsCancellationRequested)
            {
                var queue = Volatile.Read(ref _sendQueue);
                try
                {
                    await foreach (var payload in queue.Reader.ReadAllAsync(_closed.Token))
                    {
                        if (_socket.State != WebSocketState.Open) return;
                        await _socket.SendAsync(payload, WebSocketMessageType.Text, true, _closed.Token);
                    }
                }
                catch (ChannelClosedException) { /* 通道已完成 */ }

                // 队列被替换（切换为观察者模式）→ 继续消费新队列；否则说明通道已正常关闭
                if (ReferenceEquals(queue, Volatile.Read(ref _sendQueue))) return;
            }
        }
        catch (OperationCanceledException) { }
        catch (WebSocketException) { }
        catch (Exception ex)
        {
            _logger.LogDebug(ex, "连接 {Id} 发送循环异常", Id);
        }
    }

    public async Task CloseAsync(string reason)
    {
        _closing = true;
        Volatile.Read(ref _sendQueue).Writer.TryComplete();
        if (!_closed.IsCancellationRequested) await _closed.CancelAsync();
        try { await _sendLoop; } catch { /* 已处理 */ }
        if (_socket.State is WebSocketState.Open or WebSocketState.CloseReceived)
        {
            try
            {
                await _socket.CloseAsync(WebSocketCloseStatus.NormalClosure, reason, CancellationToken.None);
            }
            catch { /* 对端可能已断开 */ }
        }
    }

    public async ValueTask DisposeAsync()
    {
        await CloseAsync("disposed");
        _closed.Dispose();
    }
}
