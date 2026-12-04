using System.Diagnostics;
using FieldServer.Configuration;
using FieldServer.Messaging;

namespace FieldServer.RateLimiting;

/// <summary>
/// 每连接限流器：按消息类型分桶的令牌桶。桶在首次用到该类型时创建，
/// 生命周期与连接（WebSocketSession）一致，随会话结束被回收。
/// </summary>
public sealed class ConnectionRateLimiter
{
    private readonly RateLimitOptions _options;
    private readonly Dictionary<string, TokenBucket> _buckets = new(StringComparer.OrdinalIgnoreCase);
    private readonly object _gate = new();

    public ConnectionRateLimiter(RateLimitOptions options) => _options = options;

    /// <summary>尝试为一条消息取令牌；超限返回 false。</summary>
    public bool TryAcquire(string messageType)
    {
        if (!_options.Enabled) return true;

        lock (_gate)
        {
            if (!_buckets.TryGetValue(messageType, out var bucket))
            {
                var rate = RateFor(messageType);
                if (rate <= 0) return true; // 0 = 该类型不限流
                bucket = new TokenBucket(rate, rate * Math.Max(1, _options.BurstMultiplier));
                _buckets[messageType] = bucket;
            }
            return bucket.TryConsume();
        }
    }

    private double RateFor(string messageType) => messageType switch
    {
        MessageTypes.Move => _options.Move,
        MessageTypes.Chat => _options.Chat,
        MessageTypes.BattleAction => _options.BattleAction,
        _ => _options.Default
    };

    /// <summary>单调时钟令牌桶：每秒补充 rate 个令牌，容量 capacity（容忍突发）。</summary>
    private sealed class TokenBucket
    {
        private readonly double _rate;
        private readonly double _capacity;
        private double _tokens;
        private long _lastTicks;

        public TokenBucket(double rate, double capacity)
        {
            _rate = rate;
            _capacity = Math.Max(1, capacity);
            _tokens = _capacity;
            _lastTicks = Stopwatch.GetTimestamp();
        }

        public bool TryConsume()
        {
            var now = Stopwatch.GetTimestamp();
            var elapsed = (now - _lastTicks) / (double)Stopwatch.Frequency;
            _lastTicks = now;
            _tokens = Math.Min(_capacity, _tokens + elapsed * _rate);
            if (_tokens < 1) return false;
            _tokens -= 1;
            return true;
        }
    }
}
