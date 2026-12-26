import { useEffect, useId, useRef, useState, type InputHTMLAttributes, type ChangeEvent } from "react";
import { Icon } from "./Icon";
import "./file-input.css";

function accepts(file: File, accept: string) {
  if (!accept) return true;
  const inferred = /\.jpe?g$/i.test(file.name) ? "image/jpeg" : /\.png$/i.test(file.name) ? "image/png" : /\.webp$/i.test(file.name) ? "image/webp" : "";
  const mime = file.type || inferred;
  return accept.split(",").some(part => {
    const type = part.trim().toLowerCase();
    return type.startsWith(".") ? file.name.toLowerCase().endsWith(type) : type.endsWith("/*") ? mime.startsWith(type.slice(0,-1)) : mime === type;
  });
}

function fileSize(bytes: number) {
  return bytes<1048576?`${Math.max(1,Math.round(bytes/1024))} КБ`:`${(bytes/1048576).toFixed(1)} МБ`;
}

export function FileInput({ className = "", onChange, disabled, multiple, accept = "", compactFormat, selectedFile, ...props }:
  InputHTMLAttributes<HTMLInputElement> & {compactFormat?: string; selectedFile?: File | null}) {
  const input = useRef<HTMLInputElement>(null);
  const errorId = useId();
  const [localFiles,setFiles] = useState<File[]>([]);
  const files=selectedFile===undefined?localFiles:selectedFile?[selectedFile]:[];
  const firstFile=files[0];
  const [dragging,setDragging] = useState(false);
  const [error,setError] = useState("");
  const [preview,setPreview] = useState("");
  const depth = useRef(0);
  const images = accept.includes("image/");
  useEffect(()=>{
    const file=firstFile;
    if(!file || !(file.type.startsWith("image/") || /\.(jpe?g|png|webp)$/i.test(file.name))){setPreview("");return;}
    const url=URL.createObjectURL(file);setPreview(url);return()=>URL.revokeObjectURL(url);
  },[firstFile]);
  const change = (event: ChangeEvent<HTMLInputElement>) => {
    const selected=Array.from(event.target.files??[]);
    const invalid=selected.find(file=>!accepts(file,accept));
    if(invalid){event.target.value="";setFiles([]);setError(compactFormat==="XLSX"&&/\.xlsm?$/i.test(invalid.name)
      ?"Сохраните книгу в формате XLSX без макросов и выберите её снова.":compactFormat?`Выберите файл в формате ${compactFormat}.`:
      `Файл ${invalid.name} не подходит. Выберите ${images?"изображение JPEG, PNG или WebP":"файл разрешённого формата"}.`);}
    else {setFiles(selected);setError("");}
    onChange?.(event);
  };
  const native=<input {...props} ref={input} type="file" accept={accept} multiple={multiple} disabled={disabled} className="fr-file-native"
    aria-label={props["aria-label"]??"Выберите файл"} aria-invalid={compactFormat&&error?true:props["aria-invalid"]}
    aria-describedby={compactFormat&&error?[props["aria-describedby"],errorId].filter(Boolean).join(" "):props["aria-describedby"]} onChange={change}/>;
  return <div className={`fr-file-field ${className}`}>
    <div className={`fr-file-target ${compactFormat?"fr-file-target--compact":""} ${dragging?"is-dragging":""}`} data-disabled={disabled||undefined}
      data-selected={compactFormat&&files.length>0||undefined}
      onDragEnter={event=>{event.preventDefault();if(!input.current?.matches(":disabled")&&++depth.current===1)setDragging(true);}}
      onDragOver={event=>{event.preventDefault();event.dataTransfer.dropEffect=input.current?.matches(":disabled")?"none":"copy";}}
      onDragLeave={event=>{event.preventDefault();if(--depth.current<=0){depth.current=0;setDragging(false);}}}
      onDrop={event=>{event.preventDefault();event.stopPropagation();depth.current=0;setDragging(false);const field=input.current;if(!field||field.matches(":disabled"))return;const transfer=new DataTransfer();const dropped=Array.from(event.dataTransfer.files);for(const file of multiple?dropped:dropped.slice(0,1))transfer.items.add(file);field.files=transfer.files;field.dispatchEvent(new Event("change",{bubbles:true}));}}>
      {compactFormat?<>
        <Icon name={files.length?"report":"upload"} size={22}/>
        <div className="fr-file-compact-caption">
          {files.length?files.map((file,index)=><p key={index}>
            <strong title={file.name}>{file.name}</strong><span>{fileSize(file.size)}</span>
          </p>):<>
            <strong className="fr-file-desktop">Перетащите файл {compactFormat} сюда</strong>
            <strong className="fr-file-touch">Файл {compactFormat}</strong>
          </>}
        </div>
        <span className="fr-file-compact-picker">
          <span aria-hidden="true">{files.length?"Заменить":"Выбрать файл"}</span>
          {native}
        </span>
      </>:<>
        <Icon name={images?"camera":"upload"} size={24}/>
        <strong>{files.length?"Выбрать другой файл":images?"Прикрепить фото":"Прикрепить файл"}</strong>
        <span className="fr-file-desktop">Перетащите сюда или нажмите для выбора</span>
        <span className="fr-file-touch">Нажмите, чтобы выбрать файл</span>
        {images&&<small>JPEG, PNG или WebP</small>}
        {native}
      </>}
    </div>
    {!compactFormat&&files.length>0&&<div className="fr-file-selection">{preview&&<img src={preview} alt="Выбранное изображение"/>}<div>{files.map((file,index)=><p key={index}><strong>{file.name}</strong><span>{fileSize(file.size)}</span></p>)}</div><button type="button" disabled={disabled} aria-label="Убрать выбранный файл" onClick={()=>{const field=input.current;if(field){field.value="";field.dispatchEvent(new Event("change",{bubbles:true}));}}}><Icon name="close" size={17}/></button></div>}
    {error&&<p className="fr-file-error" id={compactFormat?errorId:undefined} role="alert">{error}</p>}
  </div>;
}
