namespace FieldServer.Configuration;

/// <summary>
/// 服务器配置，由 rooms.yaml 的 FieldServer 节绑定。
/// 新增配置项时在此处添加属性即可。
/// </summary>
public sealed class FieldServerOptions
{
    public const string SectionName = "FieldServer";

    /// <summary>启动时创建的房间数量。</summary>
    public int RoomCount { get; set; } = 128;

    /// <summary>每房间最大连接数。</summary>
    public int MaxConnectionsPerRoom { get; set; } = 64;

    /// <summary>每连接发送队列容量。</summary>
    public int SendQueueCapacity { get; set; } = 1024;

    /// <summary>单条消息最大字节数。</summary>
    public int MaxMessageBytes { get; set; } = 4096;

    /// <summary>chat 内容最大字符数（防止单条消息放大到整房间）。</summary>
    public int MaxChatLength { get; set; } = 200;

    /// <summary>观察者（dashboard 监控）连接的发送队列容量；满时丢最旧帧，不断开连接。</summary>
    public int ObserverQueueCapacity { get; set; } = 8192;

    /// <summary>每连接消息速率限制。</summary>
    public RateLimitOptions RateLimit { get; set; } = new();

    /// <summary>对战配置。</summary>
    public BattleOptions Battle { get; set; } = new();

    /// <summary>移动配置。</summary>
    public MovementOptions Movement { get; set; } = new();
}

/// <summary>
/// 每连接限流参数（令牌桶）。数值为"每秒允许的消息数"，0 = 该类型不限流。
/// 桶容量 = 速率 × BurstMultiplier，用于容忍客户端的突发发送。
/// </summary>
public sealed class RateLimitOptions
{
    /// <summary>是否启用限流。</summary>
    public bool Enabled { get; set; } = true;

    /// <summary>未单独配置的消息类型的默认速率。</summary>
    public double Default { get; set; } = 60;

    /// <summary>move 每秒上限（客户端 tick 频率通常 10~30Hz）。</summary>
    public double Move { get; set; } = 30;

    /// <summary>chat 每秒上限（需容纳客户端突发发送；ws_bench 每连接突发 100 条）。</summary>
    public double Chat { get; set; } = 200;

    /// <summary>battle_action 每秒上限。</summary>
    public double BattleAction { get; set; } = 20;

    /// <summary>突发倍率：桶容量 = 速率 × 该倍率。</summary>
    public double BurstMultiplier { get; set; } = 2;

    /// <summary>累计超限次数达到该值即断开连接（防止无限刷 error 造成放大）。</summary>
    public int MaxViolations { get; set; } = 2000;
}

/// <summary>
/// 对战参数。TeamSize=5 即 5v5；改为 3 即 3v3，无需改代码。
/// </summary>
public sealed class BattleOptions
{
    /// <summary>每队人数。</summary>
    public int TeamSize { get; set; } = 5;

    /// <summary>玩家初始血量。</summary>
    public int PlayerHp { get; set; } = 100;

    /// <summary>单次攻击伤害。</summary>
    public int AttackDamage { get; set; } = 20;

    /// <summary>攻击距离（单位），0 = 不校验距离。</summary>
    public double AttackRange { get; set; }
}

/// <summary>
/// 移动参数。场地为 [0, FieldWidth] × [0, FieldHeight] 的 2D 矩形。
/// </summary>
public sealed class MovementOptions
{
    /// <summary>场地宽度（X 上限）。</summary>
    public double FieldWidth { get; set; } = 100;

    /// <summary>场地高度（Y 上限）。</summary>
    public double FieldHeight { get; set; } = 100;

    /// <summary>移动速度上限（单位/秒），超过视为瞬移并拒绝。</summary>
    public double MoveSpeed { get; set; } = 10;

    /// <summary>速度校验容差倍率（容忍客户端 tick 抖动）。</summary>
    public double SpeedTolerance { get; set; } = 1.5;

    /// <summary>视野半径：moved 只投递给该半径内的成员（本人必收），0 = 全房间广播。</summary>
    public double VisionRange { get; set; }
}
