from flask import Flask, render_template, jsonify, request, Response, stream_with_context
from flask_cors import CORS
from load_data import load_json_files, build_graph, get_subgraph_by_event, search_nodes, ENTITY_COLORS, compute_node_degrees
from collections import Counter
from datetime import datetime
import json
import os

app = Flask(__name__)
CORS(app)

# 全局图对象
entities, relations = load_json_files()
G = build_graph(entities, relations)

# 地理位置经纬度映射（虚构数据，适配中国近海/边境情境）
# 真实项目应从数据或外部 API 加载
GEO_COORDS = {
    "安澜码头":     [121.5, 31.2],     # 长江口/上海近海
    "折冲岭":       [118.8, 32.1],     # 华东
    "青屏岛":       [122.4, 30.9],
    "东岭关":       [115.8, 28.7],
    "楠坪":         [117.3, 27.9],
    "北泽滩":       [120.3, 33.5],
    "古浪口":       [116.5, 30.2],
    "永安港":       [119.6, 25.5],
    "南礁":         [114.2, 22.5],
    "铁门峡":       [110.5, 26.4],
    "鹤湾":         [121.0, 29.8],
    "临海台":       [121.7, 28.6],
    "石门坝":       [106.7, 26.6],
    "青岚隘":       [115.4, 25.8],
    "万安滩":       [109.5, 23.4],
    "西河口":       [105.3, 28.9],
    "玉带湾":       [122.1, 30.1],
    "北角":         [113.3, 22.2],
    "东矶列岛":     [121.9, 28.4],
    "南汇边":       [121.9, 31.0],
    "黄泽山":       [122.4, 30.5],
    "东沙":         [116.7, 20.7],
    "榆林港":       [109.5, 18.2],
    "鹿回头":       [109.5, 18.2],
    "三亚外海":     [109.7, 18.0],
    "铜鼓角":       [110.5, 18.5],
}

def graph_to_cytoscape(G, subgraph=None):
    """将 NetworkX 图转换为前端 G6 可接受的格式，包含节点度数供视觉编码"""
    if subgraph is None:
        subgraph = G
    # 在子图上计算度数（反映子图中的相对中心性）
    degrees = compute_node_degrees(subgraph)
    max_degree = max(degrees.values()) if degrees else 1
    nodes = []
    for node, data in subgraph.nodes(data=True):
        node_type = data.get('type', 'default')
        deg = degrees.get(node, 0)
        # 节点大小：基础 24 + 按度数缩放（最大 48）
        size = 24 + (deg / max_degree) * 24 if max_degree else 24
        nodes.append({
            'id': node,
            'label': node,
            'type': node_type,
            'summary': data.get('summary', ''),
            'attributes': data.get('attributes', {}),
            'color': ENTITY_COLORS.get(node_type, ENTITY_COLORS['default']),
            'degree': deg,
            'size': round(size, 1)
        })
    edges = []
    for u, v, key, data in subgraph.edges(data=True, keys=True):
        conf = data.get('confidence', 0.8) or 0.8
        # 边粗细：1.0~5.0
        line_width = 1.0 + float(conf) * 4.0
        edges.append({
            'source': u,
            'target': v,
            'label': data.get('type', 'relation'),
            'fact': data.get('fact', ''),
            'evidence': data.get('evidence', ''),
            'confidence': conf,
            'lineWidth': round(line_width, 2)
        })
    return nodes, edges

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/events')
def events():
    """返回所有冲突事件列表"""
    event_nodes = [node for node, data in G.nodes(data=True) if data.get('type') == '冲突事件']
    return jsonify(event_nodes)

@app.route('/api/timeline')
def timeline():
    """返回时间线数据：按日期统计事件数量，支持 ?event= 和 ?date= 过滤"""
    event_name = request.args.get('event')
    date_param = request.args.get('date')

    # 收集所有时间节点及其关联的事件
    date_event_map = {}
    for node, data in G.nodes(data=True):
        if data.get('type') == '时间节点':
            date_str = node
            for _, target, edge_data in G.out_edges(node, data=True):
                if G.nodes[target].get('type') == '冲突事件':
                    date_event_map.setdefault(date_str, []).append(target)

    # 按 event 过滤：只保留该事件本身（count=1）
    if event_name:
        date_event_map = {d: [event_name] for d, evts in date_event_map.items() if event_name in evts}

    # 按 date 过滤：只保留该日期
    if date_param and date_param in date_event_map:
        date_event_map = {date_param: date_event_map[date_param]}
    elif date_param:
        date_event_map = {}

    # 转换为按日期排序的列表
    sorted_dates = sorted(date_event_map.keys(), key=lambda d: datetime.strptime(d, "%Y年%m月%d日"))
    timeline_data = []
    for date in sorted_dates:
        timeline_data.append({
            'date': date,
            'events': date_event_map[date],
            'count': len(date_event_map[date])
        })
    return jsonify(timeline_data)

@app.route('/api/graph')
def graph():
    """返回子图数据：
       - event：按事件展开（深度2）
       - date：按日期筛选（只保留与该日期节点邻接的实体）
       - 都不传：默认只返回事件节点
    """
    event_name = request.args.get('event')
    date_str = request.args.get('date')
    if event_name:
        sub = get_subgraph_by_event(G, event_name, depth=2)
        nodes, edges = graph_to_cytoscape(sub)
    elif date_str:
        target_events = set()
        if date_str in G and G.degree(date_str) > 0:
            for nbr in list(G.successors(date_str)) + list(G.predecessors(date_str)):
                if G.nodes[nbr].get('type') == '冲突事件':
                    target_events.add(nbr)
        if not target_events:
            for node, data in G.nodes(data=True):
                if data.get('type') == '时间节点' and node == date_str:
                    for _, target, ed in G.out_edges(node, data=True):
                        if G.nodes[target].get('type') == '冲突事件':
                            target_events.add(target)
        sub_nodes = {date_str} | target_events
        for ev in target_events:
            ev_sub = get_subgraph_by_event(G, ev, depth=2)
            sub_nodes |= set(ev_sub.nodes())
        sub = G.subgraph(sub_nodes).copy()
        nodes, edges = graph_to_cytoscape(sub)
    else:
        event_nodes = [node for node, data in G.nodes(data=True) if data.get('type') == '冲突事件']
        nodes = []
        for node in event_nodes:
            data = G.nodes[node]
            nodes.append({
                'id': node,
                'label': node,
                'type': data.get('type'),
                'summary': data.get('summary', ''),
                'attributes': data.get('attributes', {}),
                'color': ENTITY_COLORS.get(data.get('type'), ENTITY_COLORS['default'])
            })
        edges = []  # 不显示任何边
    return jsonify({'nodes': nodes, 'edges': edges})


@app.route('/api/search')
def search():
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'results': []})
    matches = search_nodes(G, query)
    results = []
    for node, data in matches[:20]:
        results.append({
            'id': node,
            'type': data.get('type'),
            'summary': data.get('summary')
        })
    return jsonify({'results': results})

@app.route('/api/node/<node_id>')
def node_detail(node_id):
    if node_id not in G:
        return jsonify({'error': 'Node not found'}), 404
    data = G.nodes[node_id]
    relations = []
    for u, v, key, edge_data in G.edges(node_id, data=True, keys=True):
        if u == node_id:
            other = v
            direction = 'out'
        else:
            other = u
            direction = 'in'
        relations.append({
            'source': u,
            'target': v,
            'type': edge_data.get('type'),
            'fact': edge_data.get('fact'),
            'evidence': edge_data.get('evidence'),
            'direction': direction
        })
    return jsonify({
        'id': node_id,
        'type': data.get('type'),
        'summary': data.get('summary'),
        'attributes': data.get('attributes', {}),
        'relations': relations
    })

@app.route('/api/geo')
def geo():
    """返回地理位置节点（含经纬度）及每个地点关联的事件列表（用于地图视图）"""
    import hashlib
    event_name = request.args.get('event', '').strip()

    geo_nodes = []
    all_geo = [(node, data) for node, data in G.nodes(data=True) if data.get('type') == '地理位置']
    for node, data in all_geo:
        coord = GEO_COORDS.get(node)
        if not coord:
            # 用名称 hash 派生一个近海坐标（范围：中国近海 105-125, 18-35）
            h = int(hashlib.md5(node.encode('utf-8')).hexdigest()[:8], 16)
            lng = 105 + (h % 2000) / 100.0
            lat = 18 + ((h // 2000) % 1700) / 100.0
            coord = [round(lng, 2), round(lat, 2)]
        events_here = set()
        direct_nbrs = set(list(G.successors(node)) + list(G.predecessors(node)))
        for nbr in direct_nbrs:
            if G.nodes[nbr].get('type') == '冲突事件':
                events_here.add(nbr)
            else:
                for nbr2 in list(G.successors(nbr)) + list(G.predecessors(nbr)):
                    if G.nodes[nbr2].get('type') == '冲突事件':
                        events_here.add(nbr2)
        # 按事件过滤：只保留与指定事件相关的地点
        if event_name:
            if event_name not in events_here:
                continue
            events_here = {event_name}
        # 每个事件可关联多个时间节点，展开为多条 event-date 记录
        event_date_list = []
        for ev in events_here:
            dates_found = []
            for u, v, ed in G.in_edges(ev, data=True):
                if G.nodes[u].get('type') == '时间节点':
                    dates_found.append(u)
            if not dates_found:
                event_date_list.append({'name': ev, 'date': ''})
            else:
                for d in dates_found:
                    event_date_list.append({'name': ev, 'date': d})
        geo_nodes.append({
            'id': node,
            'name': node,
            'lng': coord[0],
            'lat': coord[1],
            'events': event_date_list
        })
    return jsonify(geo_nodes)


@app.route('/api/insights')
def stats():
    """统计：支持 ?event= 或 ?date= 参数过滤（与 /api/graph 保持一致）"""
    from load_data import get_subgraph_by_event

    event = request.args.get('event', '').strip()
    date = request.args.get('date', '').strip()

    # 选择目标图：事件子图 / 日期关联图 / 全局
    if event:
        target_G = get_subgraph_by_event(G, event)
        scope_label = f"事件：{event}"
    elif date:
        # 日期过滤：找到该日期关联的冲突事件，再合并它们的子图
        target_G = _subgraph_by_date(date)
        scope_label = f"日期：{date}"
    else:
        target_G = G
        scope_label = "全局图谱"

    # 1. 实体类型分布（排除"时间节点"——它属于时间维度，不该混在实体里）
    entity_types = Counter()
    for node, data in target_G.nodes(data=True):
        t = data.get('type', 'default')
        if t == '时间节点':
            continue
        entity_types[t] += 1

    # 2. 关系类型分布
    relation_types = Counter()
    confidences = []
    for u, v, k, ed in target_G.edges(data=True, keys=True):
        relation_types[ed.get('type', 'relation')] += 1
        c = ed.get('confidence', 0)
        if isinstance(c, (int, float)):
            confidences.append(float(c))

    # 3. Top 10 节点（按 PageRank 排序——体现"影响力"而非"连接数"）
    try:
        import networkx as nx
        pr = nx.pagerank(target_G, alpha=0.85)
        top_nodes = sorted(pr.items(), key=lambda x: x[1], reverse=True)[:10]
    except Exception:
        top_nodes = sorted(dict(target_G.degree()).items(), key=lambda x: x[1], reverse=True)[:10]
    top_nodes_out = []
    for node_id, score in top_nodes:
        nd = target_G.nodes[node_id]
        top_nodes_out.append({
            'id': node_id,
            'name': node_id,
            'type': nd.get('type'),
            'degree': target_G.degree(node_id),
            'pagerank': round(score, 5),
            'value': round(score * 1000, 2),
            'color': ENTITY_COLORS.get(nd.get('type'), ENTITY_COLORS['default'])
        })

    # 4. 置信度分桶
    step = 0.02
    n_buckets = int(1.0 / step) + 1
    buckets = [(i*step, (i+1)*step) for i in range(n_buckets - 1)]
    buckets.append((1 - step, 1.01))
    conf_dist = [{'range': f'{lo:.2f}-{hi:.2f}', 'count': 0, 'lo': lo, 'hi': hi} for lo, hi in buckets]
    for c in confidences:
        for i, b in enumerate(conf_dist):
            if b['lo'] <= c < b['hi']:
                b['count'] += 1
                break
    conf_dist_out = [{'range': b['range'], 'count': b['count']} for b in conf_dist if b['count'] > 0]

    # 5. 时间分布（按时间节点）
    date_counts = {}
    for node, data in target_G.nodes(data=True):
        if data.get('type') == '时间节点':
            for _, target, ed in target_G.out_edges(node, data=True):
                if target_G.nodes[target].get('type') == '冲突事件':
                    date_counts[node] = date_counts.get(node, 0) + 1
    sorted_dates = sorted(date_counts.items(), key=lambda x: datetime.strptime(x[0], "%Y年%m月%d日"))
    timeline_dist = [{'date': d, 'count': c} for d, c in sorted_dates]

    return jsonify({
        'entity_types': [{'name': k, 'value': v, 'color': ENTITY_COLORS.get(k, ENTITY_COLORS['default'])} for k, v in entity_types.most_common()],
        'relation_types': [{'name': k, 'value': v} for k, v in relation_types.most_common()],
        'top_nodes': top_nodes_out,
        'confidence_dist': conf_dist_out,
        'timeline_dist': timeline_dist,
        'scope': scope_label,
        'totals': {
            'nodes': target_G.number_of_nodes(),
            'edges': target_G.number_of_edges(),
            'events': sum(1 for _, d in target_G.nodes(data=True) if d.get('type') == '冲突事件')
        }
    })


def _subgraph_by_date(date_str):
    """根据日期字符串，合并该日期关联的所有事件子图"""
    if date_str not in G.nodes:
        return G.subgraph([])
    # 该日期指向的所有冲突事件
    events_on_date = []
    for _, target, ed in G.out_edges(date_str, data=True):
        if G.nodes[target].get('type') == '冲突事件':
            events_on_date.append(target)
    # 合并所有这些事件的子图
    from load_data import get_subgraph_by_event
    sub_nodes = set()
    sub_edges = set()
    for ev in events_on_date:
        sub = get_subgraph_by_event(G, ev)
        sub_nodes.update(sub.nodes())
        sub_edges.update((u, v, k) for u, v, k in sub.edges(keys=True))
    sub_edges_with_data = []
    for u, v, k in sub_edges:
        if G.has_edge(u, v, key=k):
            sub_edges_with_data.append((u, v, k, G.edges[u, v, k]))
    import networkx as nx
    sub_G = nx.MultiDiGraph()
    for n in sub_nodes:
        sub_G.add_node(n, **G.nodes[n])
    for u, v, k, d in sub_edges_with_data:
        sub_G.add_edge(u, v, key=k, **d)
    return sub_G


def _build_graph_context(event_name=None, date_str=None, node_id=None, is_global=False):
    """构建给 LLM 的图谱上下文文本（精简版，适配小模型）"""
    parts = []

    # 确定子图
    if event_name:
        sub = get_subgraph_by_event(G, event_name, depth=2)
        parts.append(f"当前选中的冲突事件：{event_name}")
        ev_data = G.nodes.get(event_name, {})
        if ev_data.get('summary'):
            parts.append(f"事件摘要：{ev_data['summary']}")
    elif date_str:
        sub = _subgraph_by_date(date_str)
        parts.append(f"当前筛选的日期：{date_str}")
    elif node_id and node_id in G:
        sub = get_subgraph_by_event(G, node_id, depth=1) if G.nodes[node_id].get('type') == '冲突事件' else G.subgraph(list(G.predecessors(node_id)) + list(G.successors(node_id)) + [node_id]).copy()
        nd = G.nodes[node_id]
        parts.append(f"当前选中的实体：{node_id}（类型：{nd.get('type', '未知')}）")
        if nd.get('summary'):
            parts.append(f"实体摘要：{nd['summary']}")
    else:
        sub = G
        parts.append("当前为全网图谱概览（无特定过滤）。")

    # 实体概览
    entity_types = {}
    for node, data in sub.nodes(data=True):
        t = data.get('type', '未知')
        entity_types.setdefault(t, []).append(node)
    parts.append(f"\n实体总数：{sub.number_of_nodes()}，关系总数：{sub.number_of_edges()}")

    # 全网模式更激进的截断
    max_per_type = 5 if is_global else 8
    max_edges = 12 if is_global else 20

    for t, nodes in entity_types.items():
        parts.append(f"  {t}（{len(nodes)}个）：{', '.join(nodes[:max_per_type])}" + ('...' if len(nodes) > max_per_type else ''))

    # 关系列表
    parts.append("\n关键关系：")
    edge_count = 0
    for u, v, k, data in sub.edges(data=True, keys=True):
        if edge_count >= max_edges:
            parts.append(f"  ...共 {sub.number_of_edges()} 条关系")
            break
        rel_type = data.get('type', '关联')
        line = f"  {u} →[{rel_type}] {v}"
        parts.append(line)
        edge_count += 1

    return '\n'.join(parts)


# ========== DeepSeek AI 流式分析 ==========

DEEPSEEK_API_KEY = os.environ.get('DEEPSEEK_API_KEY', 'sk-xbzzwsfogjapvqxudsbdjuhqagqadplmifeddqlwdliiejcw')
DEEPSEEK_BASE_URL = os.environ.get('DEEPSEEK_BASE_URL', 'https://api.siliconflow.cn/v1')
DEEPSEEK_MODEL = os.environ.get('DEEPSEEK_MODEL', 'Qwen/Qwen2.5-7B-Instruct')


@app.route('/api/ai', methods=['POST'])
def ai_analyze():
    """流式调用 DeepSeek API，返回 SSE"""
    if not DEEPSEEK_API_KEY:
        return jsonify({'error': '未配置 DEEPSEEK_API_KEY，请在环境变量中设置'}), 500

    body = request.json or {}
    question = body.get('question', '').strip()
    event_name = body.get('event')
    date_str = body.get('date')
    node_id = body.get('node')
    is_global = body.get('global', False)

    if not question:
        return jsonify({'error': '请输入问题'}), 400

    # 构建上下文
    context = _build_graph_context(event_name=event_name, date_str=date_str, node_id=node_id, is_global=is_global)

    system_prompt = """你是一个军事情报分析助手，专注于分析知识图谱中的实体关系和事件关联。
根据提供的图谱上下文数据，回答用户的问题。要求：
1. 基于图谱数据进行分析，不要编造不存在的信息
2. 如果图谱数据不足以回答问题，请如实说明
3. 回答要结构化、有条理，适当使用列表和分级标题
4. 关注实体间的关联关系、时间线索和潜在模式
5. 使用中文回答"""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"图谱上下文数据：\n{context}\n\n用户问题：{question}"}
    ]

    def generate():
        try:
            from openai import OpenAI
            print(f"[AI] 调用 {DEEPSEEK_MODEL} @ {DEEPSEEK_BASE_URL}, 问题长度={len(question)}, 上下文长度={len(context)}")
            client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url=DEEPSEEK_BASE_URL)
            stream = client.chat.completions.create(
                model=DEEPSEEK_MODEL,
                messages=messages,
                stream=True,
                temperature=0.7,
                max_tokens=2048,
                frequency_penalty=0.5,
                presence_penalty=0.3
            )
            chunk_count = 0
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                # 兼容 Qwen 等模型的 content 字段
                content = getattr(delta, 'content', None)
                if content:
                    chunk_count += 1
                    yield f"data: {json.dumps({'content': content}, ensure_ascii=False)}\n\n"
            print(f"[AI] 流式响应完成，共 {chunk_count} 个文本 chunk")
            if chunk_count == 0:
                yield f"data: {json.dumps({'error': '模型未返回任何内容，请检查模型名或 API Key'}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            import traceback
            err_msg = f"{type(e).__name__}: {e}"
            print(f"[AI] 调用失败: {err_msg}")
            traceback.print_exc()
            yield f"data: {json.dumps({'error': err_msg}, ensure_ascii=False)}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
            'Connection': 'keep-alive'
        }
    )


if __name__ == '__main__':
    app.run(debug=True, port=5000)