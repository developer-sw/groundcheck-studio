import { useRef, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { impactURL, importPack } from './impactApi'

export function ImpactPackForm() {
  const [name, setName] = useState('수목·지주 발주 검토')
  const [draft, setDraft] = useState(false)
  const key = useRef(crypto.randomUUID())
  const add = useMutation({
    mutationFn: () => importPack(name.trim(), key.current, draft),
    retry: false,
    onSuccess: (pack) => location.assign(impactURL(pack.project_id)),
  })
  return (
    <form
      className="tool-form"
      onSubmit={(e) => {
        e.preventDefault()
        add.mutate()
      }}
    >
      <h2>조경 검증 데이터팩</h2>
      <p>수목·지주 도면, 발주 내역과 출처 자료를 별도 합성 프로젝트로 엽니다.</p>
      <label>
        데이터팩 프로젝트명
        <input
          required
          maxLength={100}
          value={name}
          disabled={add.isPending}
          onChange={(e) => {
            key.current = crypto.randomUUID()
            setName(e.target.value)
          }}
        />
      </label>
      <label>
        시작 장면
        <select value={draft ? 'draft' : 'approved'} disabled={add.isPending}
          onChange={(e) => { key.current = crypto.randomUUID(); setDraft(e.target.value === 'draft') }}>
          <option value="approved">승인 규격이 반영된 장면</option>
          <option value="draft">초안 장면에서 개정 규격과 발주 비교</option>
        </select>
      </label>
      <button className="action" disabled={!name.trim() || add.isPending}>
        {add.isPending ? '원본 반입 중…' : '데이터팩으로 프로젝트 만들기'}
      </button>
      {add.error && <p role="alert">{add.error.message}</p>}
    </form>
  )
}
