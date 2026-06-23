import json
import networkx as nx
from pathlib import Path

# 定义实体类型和关系类型的颜色映射（用于前端）
ENTITY_COLORS = {
    "人物": "#3b82f6",
    "军事组织": "#ef4444",
    "武器装备": "#10b981",
    "地理位置": "#f59e0b",
    "冲突事件": "#8b5cf6",
    "时间节点": "#6b7280",
    "default": "#9ca3af"
}


def load_json_files(data_dir="data"):
    """加载所有 JSON 文件，返回实体列表和关系列表"""
    all_entities = []
    all_relations = []
    for json_file in Path(data_dir).glob("*.json"):
        with open(json_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
            for item in data:
                all_entities.extend(item['output']['entities'])
                all_relations.extend(item['output']['relations'])
    return all_entities, all_relations


def build_graph(entities, relations):
    """构建 NetworkX 图，同时存储事件相关的节点集合"""
    G = nx.MultiDiGraph()  # 使用有向多重图，允许多种关系

    # 添加节点
    for ent in entities:
        node_id = ent['name']
        G.add_node(node_id,
                   name=ent['name'],
                   type=ent['type'],
                   summary=ent['summary'],
                   attributes=ent.get('attributes', {}))

    # 添加边
    for rel in relations:
        source = rel['source_name']
        target = rel['target_name']
        G.add_edge(source, target,
                   type=rel['type'],
                   fact=rel['fact'],
                   evidence=rel['evidence'],
                   confidence=rel['confidence'])

    return G


def get_event_names(G):
    """获取所有冲突事件节点的名称"""
    return [node for node, data in G.nodes(data=True) if data.get('type') == '冲突事件']


def get_subgraph_by_event(G, event_name, depth=2):
    """根据事件名称提取相关子图：包括事件节点本身、直接关联实体，以及这些实体向外深度为 depth 的邻域"""
    if event_name not in G:
        return nx.DiGraph()

    # BFS 收集节点
    nodes_to_include = {event_name}
    frontier = {event_name}
    for _ in range(depth):
        next_frontier = set()
        for node in frontier:
            # 出边邻居
            for neighbor in G.successors(node):
                if neighbor not in nodes_to_include:
                    nodes_to_include.add(neighbor)
                    next_frontier.add(neighbor)
            # 入边邻居
            for neighbor in G.predecessors(node):
                if neighbor not in nodes_to_include:
                    nodes_to_include.add(neighbor)
                    next_frontier.add(neighbor)
        frontier = next_frontier

    return G.subgraph(nodes_to_include).copy()


def compute_node_degrees(G):
    """计算图中每个节点的度（无向度，弱化多重边）"""
    return dict(G.degree())


def search_nodes(G, query):
    """根据名称搜索节点，返回匹配的节点列表（包含相似度排序）"""
    query_lower = query.lower()
    matches = []
    for node, data in G.nodes(data=True):
        if query_lower in node.lower():
            matches.append((node, data))
    return matches


# 可选：预计算一些统计数据
if __name__ == "__main__":
    entities, relations = load_json_files()
    G = build_graph(entities, relations)
    print(f"图构建完成：{G.number_of_nodes()} 个节点，{G.number_of_edges()} 条边")
    print(f"事件节点：{get_event_names(G)}")