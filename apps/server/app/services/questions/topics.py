import re
from dataclasses import dataclass
from unicodedata import normalize


def contains_keyword(text: str, keyword: str) -> bool:
    if keyword.isascii():
        return bool(re.search(r"(?<![a-z0-9_])" + re.escape(keyword) + r"(?![a-z0-9_])", text))
    return keyword in text


@dataclass(frozen=True)
class Topic:
    label: str
    domain: str
    aliases: tuple[str, ...]

    def matches(self, text: str) -> bool:
        return any(contains_keyword(text, alias) for alias in self.aliases)


# Topic order puts specific concepts before broad language and platform names.
_TOPICS = """缓存一致性|backend|缓存一致性,双删,删缓存
分布式锁|backend|分布式锁,redlock
缓存穿透与击穿|backend|缓存穿透,缓存击穿,缓存雪崩
Redis 持久化|backend|rdb,aof,redis持久化
Redis 数据结构|backend|redis,跳表,zset,瑞迪斯
数据库事务隔离|backend|mvcc,事务隔离,幻读,间隙锁
数据库索引|backend|数据库索引,联合索引,索引失效,b+树,索引设计
MySQL|backend|mysql,innodb,慢查询
消息队列|backend|消息队列,kafka,rocketmq,rabbitmq,消息幂等
微服务治理|backend|微服务,服务治理,限流,熔断,降级,注册中心
Java 线程池|backend|线程池,threadpoolexecutor,拒绝策略
Java 并发|backend|synchronized,volatile,aqs,并发编程,java并发
JVM 与垃圾回收|backend|jvm,垃圾回收,类加载,g1
Spring|backend|spring,springboot,ioc,aop
Go 并发|backend|goroutine,gmp,go并发,channel
FastAPI|backend|fastapi,fast api,fast-api
PostgreSQL|backend|postgresql,postgres,pgvector,asyncpg
Python|backend|python,协程,asyncio,gil
Java|backend|java,hashmap,concurrenthashmap
React 状态与渲染|frontend|react,hooks,useeffect,fiber,usestate
Vue 响应式|frontend|vue,vue3,vue2,pinia,响应式
JavaScript 事件循环|frontend|宏任务,微任务,event loop,事件循环,promise,async/await
JavaScript|frontend|javascript,闭包,原型链,防抖,节流
浏览器渲染|frontend|浏览器渲染,重排重绘,重流,回流,渲染流水线
前端性能|frontend|前端性能,首屏,lcp,web vitals,性能优化,资源加载
浏览器缓存|frontend|协商缓存,强缓存,cache-control,浏览器缓存
前端工程化|frontend|webpack,vite,前端工程化,tree shaking,monorepo
TypeScript|frontend|typescript,泛型约束
网页布局|frontend|css,flexbox,grid,盒模型
C++ 智能指针|cpp|shared_ptr,unique_ptr,weak_ptr,智能指针
C++ 对象模型|cpp|虚函数,虚表,虚析构,多态,vtable
C++ 内存与资源|cpp|raii,右值,移动语义,内存对齐,malloc
C++ STL|cpp|stl,迭代器失效,std::vector,emplace_back
C++ 并发|cpp|c++并发,无锁,原子操作,memory_order
C++|cpp|c++,cpp,c/c++
LangGraph|ai|langgraph,lang graph,langgraphjs,stategraph,asyncpostgressaver
LangChain4j|ai|langchain4j,langchain 4j
LangChain|ai|langchain,lang chain,langchainjs,lcel
AI 编程|ai|ai coding,agentic coding,vibe coding,ai编程,ai 编程
AI 应用开发|ai|ai应用开发,ai 应用开发,大模型应用开发,llm app
RAG 检索|ai|rag,检索增强,向量检索,重排序,召回率
Agent 工具调用|ai|agent,函数调用,工具调用,function calling,tool calling,mcp,智能体
LLM 推理|ai|kv cache,kv缓存,prefill,decode,vllm,推理优化,模型量化,pagedattention
Transformer 注意力|ai|transformer,attention,自注意力,注意力机制,rope
大模型训练|ai|lora,sft,rlhf,dpo,预训练,微调
大模型评测|ai|大模型评测,llm评估,模型幻觉,rag评估
机器学习|ai|机器学习,过拟合,xgboost,损失函数,特征工程,深度学习
推荐系统|ai|推荐系统,召回排序,排序模型,ctr,点击率,协同过滤
计算机视觉|ai|cnn,图像识别,卷积神经网络,目标检测,计算机视觉
模型序列训练|ai|梯度下降,rnn,lstm,梯度消失,梯度爆炸,反向传播
大语言模型|ai|llm,大模型,模型推理,pytorch
流式计算|data|flink,watermark,checkpoint,流式计算,exactly-once
Spark 数据处理|data|spark,shuffle,数据倾斜
数仓建模|data|数仓,维度建模,数据仓库,hive,事实表
SQL 分析|data|sql,窗口函数,group by,行转列
接口测试|testing|接口测试,api测试,契约测试,测试接口
用例设计|testing|测试用例,测试设计,等价类,边界值,场景测试
自动化测试|testing|自动化测试,playwright,selenium,pytest,测试框架
性能测试|testing|压测,性能测试,jmeter,负载测试
Linux|infra|linux,epoll,文件描述符,系统调用,io多路复用
容器与编排|infra|kubernetes,k8s,docker,容器编排
TCP 与网络|infra|tcp,三次握手,四次挥手,拥塞控制,time_wait,dns
HTTP 协议|infra|http,https,http2,http/2,http/3,quic
系统可观测性|infra|prometheus,可观测性,链路追踪,日志排查
动态规划|algorithms|动态规划,背包问题
树与图|algorithms|二叉树,拓扑排序,最短路,bfs,dfs,并查集
链表与数组|algorithms|链表,滑动窗口,双指针,二分查找,排序算法
业务指标|product|转化率,留存,ab测试,a/b test,漏斗分析,产品指标
需求分析|product|需求分析,需求优先级,用户调研,产品设计
"""

TOPICS = tuple(
    Topic(label, domain, tuple(alias.casefold() for alias in aliases.split(",")))
    for label, domain, aliases in (row.split("|") for row in _TOPICS.strip().splitlines())
)

DOMAIN_NAMES = {
    "backend": "后端", "frontend": "前端", "cpp": "C++", "ai": "AI",
    "data": "数据", "testing": "测试", "infra": "基础架构", "algorithms": "算法", "product": "产品",
    "general": "自定义方向",
}

ROLE_DOMAINS = {
    "frontend": ("前端", "frontend", "web前端", "web 前端", "react", "vue"),
    "cpp": ("c++", "cpp", "c/c++", "嵌入式"),
    "ai": ("算法工程师", "大模型", "人工智能", "机器学习", "ai", "llm", "nlp"),
    "data": ("大数据", "数据开发", "数据工程", "数据分析", "数据仓库", "数仓"),
    "testing": ("测试", "质量工程", "qa", "sdet"),
    "infra": ("运维", "sre", "devops", "云原生", "基础架构", "网络工程"),
    "product": ("产品经理", "产品运营", "产品设计", "用户增长"),
    "backend": ("后端", "后台", "backend", "java", "golang", "python", "服务端"),
}


def topic_by_tag(tag: str) -> Topic | None:
    key = normalize("NFKC", tag).casefold()
    return next((topic for topic in TOPICS if topic.label.casefold() == key or key in topic.aliases), None)


def topics_in(text: str, domain: str | None = None) -> tuple[Topic, ...]:
    text = normalize("NFKC", text).casefold()
    return tuple(topic for topic in TOPICS if (domain is None or topic.domain == domain) and topic.matches(text))


def role_domain(title: str) -> str | None:
    folded = normalize("NFKC", title).casefold()
    for domain, aliases in ROLE_DOMAINS.items():
        if any(contains_keyword(folded, alias) for alias in aliases):
            return domain
    return None


def collection_topics(title: str, excerpt: str, tags: tuple[str, ...]) -> tuple[Topic, ...]:
    """Keep article topics covered by any tag, including custom keywords."""

    text = normalize("NFKC", title + "\n" + excerpt).casefold()
    present = topics_in(text)
    if not tags:
        return present

    selected: dict[str, Topic] = {}
    for label in tags:
        tag = normalize("NFKC", label).casefold()
        domain = next((key for key, name in DOMAIN_NAMES.items() if tag in (key, name.casefold())), None)
        if domain:
            selected.update((topic.label, topic) for topic in present if topic.domain == domain)
            continue
        topic = topic_by_tag(tag)
        if topic:
            if topic in present:
                selected[topic.label] = topic
            continue
        if contains_keyword(text, tag):
            selected[label] = Topic(label, role_domain(title) or "general", (tag,))
    return tuple(selected.values())
