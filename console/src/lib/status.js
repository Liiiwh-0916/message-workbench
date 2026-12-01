export function replyStatus(reply) {
  if (!reply) return { key: 'NONE', label: '无草稿', tone: 'muted' }
  if (reply.delivery_state === 'CONFIRMED') return { key: 'DELIVERED', label: '已交付', tone: 'ok' }
  if (reply.delivery_state === 'SUPPRESSED') return { key: 'CANCELLED', label: '已取消', tone: 'muted' }
  if (reply.delivery_state === 'UNKNOWN') return { key: 'DELIVERY_UNKNOWN', label: '交付未知', tone: 'bad' }
  const send = reply.send_status
  if (send === 'CLAIMED') return { key: 'CLAIMED', label: '发送中', tone: 'wait' }
  if (send === 'PENDING_APPROVAL') return { key: 'PENDING_APPROVAL', label: '待审核', tone: 'warn' }
  if (send === 'QUEUED') return { key: 'QUEUED', label: '已加入队列', tone: 'wait' }
  if (send === 'UNKNOWN') return { key: 'SEND_UNKNOWN', label: '发送未知', tone: 'bad' }
  if (send === 'PENDING_SEND' || send === 'SENDING') return { key: 'SENDING', label: '发送中', tone: 'wait' }
  if (send === 'SENT_UNVERIFIED') return { key: 'SENT_UNVERIFIED', label: '已发送待确认', tone: 'warn' }
  if (send === 'FAILED') return { key: 'SEND_FAILED', label: '发送失败', tone: 'bad' }
  if (send === 'DRY_RUN') return { key: 'DRY_RUN', label: '未发送', tone: 'muted' }
  if (reply.delivery_state === 'GENERATED') return { key: 'READY', label: '待发送', tone: 'wait' }
  return { key: 'UNKNOWN', label: '状态未知', tone: 'muted' }
}
