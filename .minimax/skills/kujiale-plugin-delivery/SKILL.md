---
name: kujiale-plugin-delivery
description: >-
  Develop and validate KuJiaLe tool plugins with the project MCP and local delivery gates.
  Use this skill when asked to “开发酷家乐工具插件”, “生成酷家乐插件”, or fix KuJiaLe miniapp UI/VM code.
  Do not use for ordinary KuJiaLe account support or modifying the MCP server itself.
---

# 酷家乐工具插件交付

## 输入与边界

确认用户需求、项目路径、已有工程和目标 SDK；技术栈可以由现有工程决定，无法安全判断再询问。只在用户授权的目录写入；真实宿主涉及登录、方案和模型时保留用户控制，不修改或保存方案数据。MCP 规则层是项目维护的 POC 规则，不冒充官方完整规范。

## 执行

1. 发现并核验 MCP：本机项目校验工具读取的是服务端本地路径，公网 MCP 不能读取客户端项目。确认可访问的工具清单、SDK 版本和本地校验能力；未启用则报告 BLOCKED，不绕过。公网 HTTP 不上传源码、密钥或敏感信息。
2. 调用 get_plugin_constraints；检查 truncated 和 total_count，若不完整则按组件补齐。新建工程需要最小骨架时调用 get_plugin_scaffold。根据现有工程选择技术栈并确认约束。
3. 对未知的 API、类型、示例或 UI/VM 消息机制先用 MCP 查证；not_found、version_unavailable、证据不充分和服务异常各自如实处理。不按模型记忆编造方法，也不把未验证版本的示例当作已验证。
4. 生成或修改最小代码，保持 UI 与 VM 分离；UI 请求 VM、VM 返回 UI 的消息两端一致。需要联网时遵守规则层约束，不把凭据放入前端或日志。
5. 使用 validate_api_usage 检查各文件，再由本机 validate_plugin_project 验证项目。关注 Critical/High、SCOPE_UNCERTAIN 和被截断内容；误报可记录证据，但不能伪称门禁已通过。按诊断做有界修复并复验。
6. 按工程要求单独运行类型检查和构建，启动本地 HTTP 服务后验证 manifest、frame、main、CORS 和 OPTIONS；build_status=NOT_RUN 不是构建成功。只凭静态检查不能宣称真实宿主运行通过。
7. 只有用户授权且具备账号、方案和实际宿主时才进行宿主验收；登录、验证码和平台授权由用户处理。检查实际读取的数据、交互、运行错误；不可达时保留为待验证，不以模拟结果代替。

## 交付

逐项报告静态/API 校验、类型检查、构建、HTTP/CORS/OPTIONS 和宿主功能的 PASS / FAIL / SKIPPED，以及调用工具、SDK 版本、失败原因、剩余风险。所有机器检查完成但宿主未验时可报告 READY_FOR_HOST_VALIDATION；Critical/High 未解决、证据不足或无法执行要求检查时报告 BLOCKED。不要把样例耗时或单次结果扩展成普遍效率提升。
