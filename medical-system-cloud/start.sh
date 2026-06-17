#!/bin/bash
# 智能健康监控系统 — 一键启动脚本
set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  智能健康监控系统 — 启动中${NC}"
echo -e "${GREEN}========================================${NC}"

# 1. 检查依赖
echo -e "\n${YELLOW}[1/5] 检查 Python 依赖...${NC}"
python3 -c "import fastapi, uvicorn, paho.mqtt, pandas, numpy, influxdb_client, sqlalchemy, pymysql" 2>/dev/null || {
    echo -e "${RED}依赖缺失，正在安装...${NC}"
    pip install --break-system-packages -r requirements.txt
}

# 2. 启动 Docker 服务
echo -e "\n${YELLOW}[2/5] 检查 Docker 服务...${NC}"
if command -v docker &>/dev/null; then
    if docker compose ps --format json 2>/dev/null | grep -q "running"; then
        echo -e "${GREEN}Docker 服务已运行${NC}"
    else
        echo -e "启动 Docker Compose 服务..."
        docker compose up -d
        echo -e "${YELLOW}等待服务初始化 (30s)...${NC}"
        sleep 30
    fi
    docker compose ps
else
    echo -e "${YELLOW}Docker 未安装，请手动启动 Mosquitto / InfluxDB / MySQL${NC}"
fi

# 3. 启动云端 API
echo -e "\n${YELLOW}[3/5] 启动云端 API (端口 8000)...${NC}"
python3 -m cloud.api.main &
API_PID=$!
echo "API PID: $API_PID"
sleep 3

# 4. 启动边缘处理器
echo -e "\n${YELLOW}[4/5] 启动边缘处理器...${NC}"
python3 edge/edge_processor.py &
EDGE_PID=$!
echo "Edge PID: $EDGE_PID"
sleep 2

# 5. 启动数据模拟器
echo -e "\n${YELLOW}[5/5] 启动数据模拟器 (3患者, 2s间隔)...${NC}"
python3 simulator/data_simulator.py --patients 3 --interval 2 &
SIM_PID=$!
echo "Simulator PID: $SIM_PID"

echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  ✅ 系统已全部启动！${NC}"
echo -e "${GREEN}========================================${NC}"
echo -e "前端界面:  ${GREEN}http://localhost:8000${NC}"
echo -e "API 文档:  ${GREEN}http://localhost:8000/docs${NC}"
echo -e "InfluxDB:  ${GREEN}http://localhost:8086${NC}"
echo ""
echo -e "进程 PID: API=$API_PID  Edge=$EDGE_PID  Sim=$SIM_PID"
echo -e "停止全部: ${YELLOW}kill $API_PID $EDGE_PID $SIM_PID${NC}"
echo ""

# 保存 PID
echo "$API_PID $EDGE_PID $SIM_PID" > .pids

wait
