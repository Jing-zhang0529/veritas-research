已回答：ROS2 与 ROS1 的主要区别包括通信架构（DDS 分布式 vs Master 中心化）、实时性支持、操作系统兼容性、中间件抽象层设计、构建工具链、节点生命周期管理机制及 QoS 控制能力；这些区别在多篇证据中被一致指出 [S1][S3][S4][S5][S9][S13][S15]。其余材料仅用于补充说明或背景铺垫，故不予列入。

---

### 一、通信架构与核心依赖机制  
- ROS1 依赖中心化的 `roscore`（即 Master 节点）进行节点发现与通信协调，Master 故障将导致整个系统瘫痪 [S1][S9][S13]。  
- ROS2 采用基于 DDS（Data Distribution Service）的去中心化发现机制，通过 DDS 抽象层（RMW）屏蔽不同 DDS 实现（如 Cyclone DDS、Fast DDS）差异，实现节点自主发现与通信 [S3][S4][S5][S6][S13][S16]。  
- ROS2 彻底移除了 Master 节点，改由 DDS 的内置 Discovery 协议保障分布式可靠性 [S9][S13][S16]。  
- ROS1 使用 TCPROS/UDPROS 协议栈，而 ROS2 底层完全替换为 DDS 标准，支持发布/订阅、服务调用与动作（Action）三类通信原语 [S6][S13][S15]。  

### 二、实时性、QoS 与跨平台能力  
- ROS2 原生支持软实时与硬实时场景，可运行于 RTOS 甚至裸机环境；ROS1 无实时保障，不满足时序敏感应用需求 [S3][S4][S7]。  
- ROS2 引入可配置的 QoS（Quality of Service）策略，允许用户对消息可靠性、历史深度、传输延迟、资源限制等进行细粒度控制，提升弱网/工业现场下的通信鲁棒性 [S3][S4][S5]。  
- ROS2 支持 Linux、Windows、macOS 及 RTOS；ROS1 仅官方支持 Linux（Ubuntu）[S4][S13]。  

### 三、构建系统、工具链与开发接口  
- ROS1 使用 `catkin` 构建系统与 `rosbuild` 工具链；ROS2 使用 `colcon` 构建工具与 `ament` 元构建系统，支持 `ament_cmake` 和 `ament_python` 等构建类型 [S2][S9][S10]。  
- ROS1 功能包创建命令为 `catkin_create_pkg`；ROS2 对应命令为 `ros2 pkg create --build-type [ament_cmake|ament_python]` [S2]。  
- ROS2 重构了客户端库（RCL），提供统一 C++/Python API（如 `rclpy`），并重新设计参数服务器、Launch 系统与节点生命周期管理机制 [S1][S9][S11]。  

### 四、安全、部署与工业适用性  
- ROS2 在设计之初即纳入安全性考量，支持 DDS 内置的安全插件（如加密、认证、访问控制），而 ROS1 缺乏原生安全机制 [S5]。  
- ROS2 支持跨机分布式组网、异构平台部署（如 MCU + 上位机），并通过 micro-ROS 实现与底层实时驱动的打通 [S5][S6]。  
- ROS2 解决了 ROS1 在工业场景中暴露的短板：时间确定性差、跨机通信不稳定、安全机制缺失，已成为移动机器人、机械臂、四足机器人与工业自动化领域的主流中间件框架 [S5]。  

口径：检索共覆盖 1 个主问题（ROS2 与 ROS1 主要区别），全部 8 篇材料正文均含【ROS2】【ROS1】实体；未引用材料[S7][S8][S11][S12]因内容聚焦 ROS 概念定义、自动驾驶案例或安装提示，未提供二者对比性差异陈述，故未列入上述要点。